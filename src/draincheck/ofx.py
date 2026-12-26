"""OFX and QIF import: the other two formats banks actually export.

OFX comes in two dialects that must both work: 1.x "SGML" style, where leaf
tags have no closing tag (``<TRNAMT>-15.49<NAME>NETFLIX``), and 2.x XML style
with proper closing tags. QIF is Quicken's line-oriented format
(``!Type:Bank`` sections of single-letter fields terminated by ``^``).

Like the CSV parser, this module is dependency-free and forgiving about
individual malformed records, but it raises ``ValueError`` when the input
contains nothing it can interpret at all. Only money-out transactions are
returned, as :class:`~draincheck.parse.Transaction` with positive
``amount_cents``, in file order.
"""

from __future__ import annotations

import html
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from .parse import Transaction, normalize_merchant

__all__ = [
    "looks_like_ofx",
    "looks_like_qif",
    "parse_ofx_text",
    "parse_qif_text",
]

# OFX TRNTYPE values that are money in, whatever sign the amount carries
# (a negative CREDIT is a reversal of a credit, not a purchase).
_CREDIT_TYPES = {"CREDIT", "DEP", "DIRECTDEP", "INT", "DIV"}

# OFX TRNTYPE values that are money out even when a bank reports the amount
# as a positive number. Ambiguous types (PAYMENT, XFER, OTHER, HOLD) fall
# back to the amount's sign: a positive PAYMENT on a credit card is the
# cardholder paying the bill, not a charge.
_DEBIT_TYPES = {
    "DEBIT",
    "DIRECTDEBIT",
    "REPEATPMT",
    "FEE",
    "SRVCHG",
    "ATM",
    "POS",
    "CHECK",
    "CASH",
}

# NAME values that describe the mechanism, not the merchant; when one of
# these shows up, the MEMO usually carries the actual merchant.
_GENERIC_NAMES = {
    "POS",
    "POS PURCHASE",
    "DEBIT",
    "DEBIT PURCHASE",
    "CARD PURCHASE",
    "PURCHASE",
    "CHECK",
    "WITHDRAWAL",
    "PAYMENT",
    "ACH DEBIT",
    "ACH",
    "EFT",
}


# --------------------------------------------------------------------------
# Shared helpers
# --------------------------------------------------------------------------


def _clean_text(raw: str) -> str:
    """Decode entities and collapse whitespace in a statement field."""
    return re.sub(r"\s+", " ", html.unescape(raw)).strip()


def _describe(primary: str, secondary: str) -> tuple[str, str]:
    """Combine a name/payee with a memo into (description, merchant source).

    The primary (NAME / payee) wins for merchant normalization unless it is
    a generic mechanism label; the description keeps both pieces of text
    unless one already contains the other.
    """
    primary = _clean_text(primary)
    secondary = _clean_text(secondary)
    if primary and secondary:
        if primary.upper() in _GENERIC_NAMES:
            return f"{primary} - {secondary}", secondary
        lowered_p, lowered_s = primary.lower(), secondary.lower()
        if lowered_p in lowered_s:
            return secondary, primary
        if lowered_s in lowered_p:
            return primary, primary
        return f"{primary} - {secondary}", primary
    if primary:
        return primary, primary
    if secondary:
        return secondary, secondary
    return "Unknown", "Unknown"


def _parse_amount_cents(raw: str) -> int | None:
    """Parse a signed amount to signed cents. None if unparseable.

    Handles parentheses/trailing-minus negatives, currency symbols,
    thousands separators, and both decimal conventions: ``1,234.56`` and
    ``1.234,56`` (whichever separator comes last is the decimal point),
    plus bare comma decimals like ``15,49``. A lone comma followed by
    exactly three digits in a thousands grouping (``1,234``) is treated
    as a thousands separator, not a decimal.
    """
    if raw is None:
        return None
    text = _clean_text(str(raw)).replace("\u00a0", "").replace(" ", "")
    if not text:
        return None
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1]
    upper = text.upper()
    if upper.endswith("CR"):
        negative = False  # credit: money in
        text = text[:-2]
    elif upper.endswith("DR"):
        negative = True  # debit: money out
        text = text[:-2]
    if text.endswith("-"):
        negative = True
        text = text[:-1]
    if text.startswith(("+", "-")):
        negative = negative or text[0] == "-"
        text = text[1:]
    # Drop currency symbols / codes and Swiss-style apostrophe separators.
    text = re.sub(r"[^0-9.,]", "", text)
    if not re.fullmatch(r"[0-9][0-9.,]*|[.,][0-9]+", text):
        return None
    if "." in text and "," in text:
        decimal_sep = "." if text.rfind(".") > text.rfind(",") else ","
        thousands_sep = "," if decimal_sep == "." else "."
        text = text.replace(thousands_sep, "").replace(decimal_sep, ".")
    elif "," in text:
        if re.fullmatch(r"[0-9]{1,3}(,[0-9]{3})+", text):
            text = text.replace(",", "")
        elif text.count(",") == 1:
            text = text.replace(",", ".")
        else:
            head, _, tail = text.rpartition(",")
            text = head.replace(",", "") + "." + tail
    elif text.count(".") > 1:
        if re.fullmatch(r"[0-9]{1,3}(\.[0-9]{3})+", text):
            text = text.replace(".", "")
        else:
            head, _, tail = text.rpartition(".")
            text = head.replace(".", "") + "." + tail
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    cents = int((abs(value) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return -cents if negative else cents


# --------------------------------------------------------------------------
# OFX
# --------------------------------------------------------------------------

_OFX_HINT = re.compile(
    r"OFXHEADER\s*:|<\s*(?:OFX|STMTTRN|BANKMSGSRSV1|CREDITCARDMSGSRSV1|"
    r"CCSTMTRS|STMTRS)\b",
    re.IGNORECASE,
)


def looks_like_ofx(text: str) -> bool:
    """True if the text carries OFX markers (header or statement tags)."""
    if not isinstance(text, str) or not text.strip():
        return False
    return bool(_OFX_HINT.search(text))


def _stmtrn_blocks(text: str) -> list[str]:
    """Return the inner text of every STMTTRN aggregate, in order.

    Scanning for STMTTRN generically covers bank (BANKMSGSRSV1/STMTRS) and
    credit-card (CREDITCARDMSGSRSV1/CCSTMTRS) sections alike. SGML exports
    close the aggregate but not its leaves; sloppier exports may omit even
    the aggregate close, so a block ends at its closing tag, the next
    STMTTRN, or the end of the enclosing statement, whichever comes first.
    """
    starts = [
        m
        for m in re.finditer(r"<STMTTRN\b[^>]*>", text, re.IGNORECASE)
        if not m.group(0).endswith("/>")
    ]
    blocks: list[str] = []
    for i, match in enumerate(starts):
        start = match.end()
        end = starts[i + 1].start() if i + 1 < len(starts) else len(text)
        closing = re.search(r"</STMTTRN\s*>", text[start:end], re.IGNORECASE)
        if closing:
            end = start + closing.start()
        else:
            tail = re.search(
                r"</(?:BANKTRANLIST|CCSTMTRS|STMTRS|CREDITCARDMSGSRSV1|"
                r"BANKMSGSRSV1|OFX)\s*>",
                text[start:end],
                re.IGNORECASE,
            )
            if tail:
                end = start + tail.start()
        blocks.append(text[start:end])
    return blocks


def _ofx_field(block: str, tag: str) -> str:
    """Extract a leaf tag's value from an STMTTRN block (SGML or XML)."""
    match = re.search(
        rf"<{tag}\b[^>]*(?<!/)>(?:<!\[CDATA\[(.*?)\]\]>|([^<]*))",
        block,
        re.IGNORECASE | re.DOTALL,
    )
    if not match:
        return ""
    value = match.group(1) if match.group(1) is not None else match.group(2)
    return _clean_text(value or "")


_OFX_DATE = re.compile(
    r"^(\d{4})(\d{2})(\d{2})"
    r"(?:(\d{2})(\d{2})(\d{2})?)?"  # optional HHMM[SS]
    r"(?:\.\d+)?"  # optional fractional seconds
    r"(?:\[[^\]]*\])?$"  # optional [gmt offset:tz name]
)
_OFX_DATE_DASHED = re.compile(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[T ].*)?$")


def _parse_ofx_date(raw: str) -> date | None:
    """Parse an OFX DTPOSTED value; the time/tz suffix is not needed."""
    text = raw.strip()
    match = _OFX_DATE.match(text) or _OFX_DATE_DASHED.match(text)
    if not match:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def parse_ofx_text(text: str) -> list[Transaction]:
    """Parse OFX 1.x (SGML) or 2.x (XML) statement text.

    Returns money-out transactions only: negative TRNAMT, or a debit
    TRNTYPE (DEBIT, POS, FEE, ...) even if the amount is reported
    positive. Credits, deposits, interest, dividends, card payments and
    zero amounts are skipped. Raises ``ValueError`` if there are no
    STMTTRN blocks or none of them can be interpreted.
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("OFX input is empty; expected an OFX statement export")
    blocks = _stmtrn_blocks(text)
    if not blocks:
        raise ValueError(
            "no <STMTTRN> transactions found; this does not look like an "
            "OFX bank or credit-card statement"
        )

    transactions: list[Transaction] = []
    interpreted = 0  # blocks understood, including legitimately skipped ones
    problems: list[str] = []
    for index, block in enumerate(blocks, start=1):
        trntype = _ofx_field(block, "TRNTYPE").upper()
        raw_date = _ofx_field(block, "DTPOSTED") or _ofx_field(block, "DTUSER")
        raw_amount = _ofx_field(block, "TRNAMT")
        when = _parse_ofx_date(raw_date) if raw_date else None
        signed = _parse_amount_cents(raw_amount) if raw_amount else None
        if when is None or signed is None:
            missing = []
            if when is None:
                missing.append(f"DTPOSTED {raw_date!r}" if raw_date else "DTPOSTED")
            if signed is None:
                missing.append(f"TRNAMT {raw_amount!r}" if raw_amount else "TRNAMT")
            problems.append(f"transaction {index}: unparseable {' and '.join(missing)}")
            continue
        interpreted += 1
        if signed == 0 or trntype in _CREDIT_TYPES:
            continue
        if signed > 0 and trntype not in _DEBIT_TYPES:
            continue  # deposit, refund, card payment, ...
        # NAME may live directly in STMTTRN or inside a PAYEE aggregate;
        # either way the first NAME in the block is the payee's.
        description, merchant_source = _describe(
            _ofx_field(block, "NAME"), _ofx_field(block, "MEMO")
        )
        transactions.append(
            Transaction(
                date=when,
                description=description,
                merchant=normalize_merchant(merchant_source),
                amount_cents=abs(signed),
            )
        )

    if interpreted == 0:
        raise ValueError(
            "found OFX transactions but none could be parsed: "
            + "; ".join(problems[:3])
        )
    return transactions


# --------------------------------------------------------------------------
# QIF
# --------------------------------------------------------------------------

_QIF_SUPPORTED_TYPES = {"bank", "ccard", "cash"}
_QIF_FIELD_CODES = set("DTUPMLNCA")
_QIF_TYPE_LINE = re.compile(r"^\s*!Type\s*:\s*(Bank|CCard|Cash)\b", re.IGNORECASE)


def looks_like_qif(text: str) -> bool:
    """True if the text carries a QIF section header or QIF records."""
    if not isinstance(text, str) or not text.strip():
        return False
    lines = text.splitlines()
    if any(_QIF_TYPE_LINE.match(line) for line in lines):
        return True
    # Headerless QIF: D/T field lines with ^ record terminators.
    has_terminator = any(line.strip() == "^" for line in lines)
    has_date = any(re.match(r"D\d", line.strip()) for line in lines)
    has_amount = any(re.match(r"[TU]-?\(?\d", line.strip()) for line in lines)
    return has_terminator and has_date and has_amount


def _qif_records(text: str) -> tuple[list[dict[str, str]], list[str]]:
    """Collect raw records from supported QIF sections.

    Returns (records, unsupported section names seen). ``!Account`` header
    blocks and unsupported sections (``!Type:Invst``, ``!Type:Cat``, ...)
    are skipped. Split lines (S/E/$) are ignored: the record total in T/U
    is what counts, once.
    """
    records: list[dict[str, str]] = []
    unsupported: list[str] = []
    section: str | None = None  # None = no header seen yet (headerless file)
    supported = True
    current: dict[str, str] | None = None

    def flush() -> None:
        nonlocal current
        if current is not None and supported and current:
            records.append(current)
        current = None

    for raw_line in text.lstrip("\ufeff").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("!"):
            directive = line[1:].strip()
            lowered = directive.lower()
            if lowered.startswith("type:"):
                flush()
                section = directive.split(":", 1)[1].strip()
                supported = section.lower() in _QIF_SUPPORTED_TYPES
                if not supported and section not in unsupported:
                    unsupported.append(section)
            elif lowered.startswith("account"):
                flush()
                section = "Account"
                supported = False
            # !Clear / !Option and friends: directives, not data.
            continue
        if line == "^":
            flush()
            continue
        if not supported:
            continue
        code = line[0].upper()
        if code not in _QIF_FIELD_CODES:
            continue  # split lines, unknown codes, stray text
        if current is None:
            current = {}
        # First occurrence wins (a second T/U pair is the same amount).
        current.setdefault(code, line[1:].strip())
    # Forgive a final record missing its ^ terminator.
    if current is not None and supported and ("D" in current and ("T" in current or "U" in current)):
        records.append(current)
    return records, unsupported


def _infer_qif_dayfirst(raw_dates: list[str]) -> bool:
    """Day-first if any a/b/yyyy date has a > 12 (and vice versa)."""
    for raw in raw_dates:
        match = re.match(r"\s*(\d{1,2})[/.\-](\d{1,2})[/.\-']", raw or "")
        if match:
            first, second = int(match.group(1)), int(match.group(2))
            if first > 12 and second <= 12:
                return True
            if second > 12 and first <= 12:
                return False
    return False


_QIF_DATE = re.compile(r"^(\d{1,2})[/.\-](\d{1,2})(?:[/.\-'](\d{2,4}))?$")
_QIF_DATE_ISO = re.compile(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$")


def _parse_qif_date(raw: str, dayfirst: bool) -> date | None:
    """Parse a QIF D field: MM/DD/YYYY, MM/DD'YY, or day-first variants."""
    text = raw.strip().replace(" ", "")
    match = _QIF_DATE_ISO.match(text)
    if match:
        year, month, day = (int(match.group(i)) for i in (1, 2, 3))
    else:
        match = _QIF_DATE.match(text)
        if match and match.group(3):
            first, second = int(match.group(1)), int(match.group(2))
            day, month = (first, second) if dayfirst else (second, first)
            year = int(match.group(3))
            if year < 100:
                year += 2000 if year <= 69 else 1900
        elif re.fullmatch(r"\d{8}", text):
            year, month, day = int(text[:4]), int(text[4:6]), int(text[6:])
        else:
            # Last resort: "5 Jan 2026" / "Jan 5 2026" style exports.
            for fmt in ("%d%b%Y", "%b%d%Y", "%d%B%Y", "%B%d%Y"):
                try:
                    return datetime.strptime(text.replace(",", ""), fmt).date()
                except ValueError:
                    continue
            return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_qif_text(text: str) -> list[Transaction]:
    """Parse QIF bank / credit-card text (``!Type:Bank`` / ``!Type:CCard``).

    Returns money-out transactions only: negative T (or U) amounts.
    Deposits, card payments, zero amounts, and internal transfers (a
    bracketed category like ``[Savings]``) are skipped. Ambiguous
    ``a/b/yyyy`` dates are read month-first unless some date in the file
    has a first component over 12, which makes the file day-first.
    Raises ``ValueError`` if there are no usable records.
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("QIF input is empty; expected a QIF export")
    records, unsupported = _qif_records(text)
    if not records:
        detail = (
            f" (only unsupported sections found: {', '.join(unsupported)})"
            if unsupported
            else ""
        )
        raise ValueError(
            "no QIF transactions found; expected !Type:Bank or !Type:CCard "
            f"sections with ^-terminated records{detail}"
        )

    dayfirst = _infer_qif_dayfirst([r.get("D", "") for r in records])
    transactions: list[Transaction] = []
    interpreted = 0
    problems: list[str] = []
    for index, record in enumerate(records, start=1):
        raw_date = record.get("D", "")
        raw_amount = record.get("T") or record.get("U") or ""
        when = _parse_qif_date(raw_date, dayfirst) if raw_date else None
        signed = _parse_amount_cents(raw_amount) if raw_amount else None
        if when is None or signed is None:
            missing = []
            if when is None:
                missing.append(f"D {raw_date!r}" if raw_date else "D (date)")
            if signed is None:
                missing.append(f"T {raw_amount!r}" if raw_amount else "T (amount)")
            problems.append(f"record {index}: unparseable {' and '.join(missing)}")
            continue
        interpreted += 1
        if signed >= 0:
            continue  # deposit, refund, card payment, or zero
        category = record.get("L", "").strip()
        if category.startswith("[") and "]" in category:
            continue  # internal transfer, e.g. L[Savings]
        payee = record.get("P", "")
        memo = record.get("M", "")
        if not payee and not memo and category:
            # Fall back to the leaf of e.g. Expenses:Subscriptions/Home.
            memo = category.split("/")[0].rsplit(":", 1)[-1]
        description, merchant_source = _describe(payee, memo)
        transactions.append(
            Transaction(
                date=when,
                description=description,
                merchant=normalize_merchant(merchant_source),
                amount_cents=abs(signed),
            )
        )

    if interpreted == 0:
        raise ValueError(
            "found QIF records but none could be parsed: " + "; ".join(problems[:3])
        )
    return transactions
