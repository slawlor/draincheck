"""Parsing bank/credit-card CSV exports and normalizing merchant names.

Everything here is deliberately dependency-free and forgiving: real bank
exports disagree about column names, date formats, delimiters, and whether
expenses are positive or negative. DrainCheck's job is to absorb that mess.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

# --------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Transaction:
    date: date
    description: str  # raw, as exported
    merchant: str  # normalized
    amount_cents: int  # always positive: money out


@dataclass
class ParseResult:
    transactions: list[Transaction] = field(default_factory=list)
    rows_read: int = 0
    rows_skipped: int = 0
    duplicates_removed: int = 0
    files: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------
# Merchant normalization
# --------------------------------------------------------------------------

_PROCESSOR_PREFIXES = [
    "SQ *",
    "TST*",
    "DD *",
    "PAYPAL *",
    "PP*",
    "POS ",
    "DEBIT ",
    "CHECKCARD ",
    "VISA ",
    "MASTERCARD ",
    "RECURRING ",
    "AUTOPAY ",
    "AUTO PAY ",
    "BILL PAY ",
    "ONLINE ",
    "WWW.",
]

# Substring -> canonical display name. Order matters (specific first).
_CANONICAL = [
    ("AMAZON PRIME", "Amazon Prime"),
    ("AMZN PRIME", "Amazon Prime"),
    ("NETFLIX", "Netflix"),
    ("SPOTIFY", "Spotify"),
    ("HULU", "Hulu"),
    ("DISNEY", "Disney+"),
    ("YOUTUBE", "YouTube"),
    ("APPLE", "Apple"),
    ("ICLOUD", "Apple"),
    ("GOOGLE", "Google"),
    ("MICROSOFT", "Microsoft"),
    ("ADOBE", "Adobe"),
    ("AMZN", "Amazon"),
    ("AMAZON", "Amazon"),
    ("DOORDASH", "DoorDash"),
    ("UBER", "Uber"),
    ("LYFT", "Lyft"),
    ("PELOTON", "Peloton"),
    ("STRAVA", "Strava"),
    ("DROPBOX", "Dropbox"),
    ("NOTION", "Notion"),
    ("GITHUB", "GitHub"),
    ("NYTIMES", "NYTimes"),
    ("NEW YORK TIMES", "NYTimes"),
]

_NOISE_WORDS = {
    "COM",
    "CA",
    "INC",
    "LLC",
    "LTD",
    "CORP",
    "BILL",
    "PAYMENT",
    "PURCHASE",
    "RECURRING",
    "SUBSCRIPTION",
    "MEMBERSHIP",
    "ONLINE",
    "WWW",
}

_REGION_CODES = {
    "AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK",
    "YT", "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI",
    "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN",
    "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH",
    "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA",
    "WV", "WI", "WY", "DC",
}


def normalize_merchant(description: str) -> str:
    """Turn a raw statement description into a stable merchant name.

    >>> normalize_merchant("SQ *BLUE BOTTLE #4821")
    'Blue Bottle'
    >>> normalize_merchant("NETFLIX.COM")
    'Netflix'
    >>> normalize_merchant("APPLE.COM/BILL")
    'Apple'
    """
    text = " " + description.upper().strip() + " "
    for prefix in _PROCESSOR_PREFIXES:
        if prefix in text:
            # Keep whatever follows a processor prefix; drop what precedes.
            text = " " + text.split(prefix, 1)[1]
    for needle, canonical in _CANONICAL:
        if needle in text:
            return canonical
    # Drop phone numbers, long reference codes, and store numbers.
    text = re.sub(r"\b\d{3}[-. ]\d{3}[-. ]\d{4}\b", " ", text)
    text = re.sub(r"#\s*\d+", " ", text)
    text = re.sub(r"\b[A-Z0-9]*\d[A-Z0-9]*\b", lambda m: " " if len(m.group()) >= 5 else m.group(), text)
    text = re.sub(r"[^A-Z&' ]+", " ", text)
    words = [w for w in text.split() if w not in _NOISE_WORDS and len(w) > 1]
    while len(words) > 2 and words[-1] in _REGION_CODES:
        words.pop()
    if not words:
        return description.strip().title() or "Unknown"
    return " ".join(w.capitalize() for w in words[:4])


# --------------------------------------------------------------------------
# Amount and date parsing
# --------------------------------------------------------------------------

_AMOUNT_CLEAN = re.compile(r"[^0-9.\-]")


def parse_amount(raw: str) -> int | None:
    """Parse a money string to signed cents. None if unparseable."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1]
    upper = text.upper()
    if upper.endswith("CR"):
        negative = True
        text = text[:-2]
    elif upper.endswith("DR"):
        text = text[:-2]
    text = _AMOUNT_CLEAN.sub("", text.replace(",", ""))
    if not text or text in {"-", "."}:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    cents = int(round(abs(value) * 100))
    if negative or value < 0:
        cents = -cents
    return cents


_DATE_FORMATS = [
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%Y.%m.%d",
    "%b %d %Y",
    "%B %d %Y",
    "%d %b %Y",
    "%d %B %Y",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
]


def _parse_date(raw: str, dayfirst: bool) -> date | None:
    text = str(raw).strip()
    if not text:
        return None
    # Strip a trailing time component from otherwise plain dates.
    text = re.sub(r"\s+\d{1,2}:\d{2}(:\d{2})?\s*(AM|PM)?$", "", text, flags=re.I)
    text = text.replace(",", "")
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    slash = ["%d/%m/%Y", "%m/%d/%Y"] if dayfirst else ["%m/%d/%Y", "%d/%m/%Y"]
    dash = ["%d-%m-%Y", "%m-%d-%Y"] if dayfirst else ["%m-%d-%Y", "%d-%m-%Y"]
    for fmt in slash + dash + ["%m/%d/%y", "%d/%m/%y"]:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _infer_dayfirst(raw_dates: list[str]) -> bool:
    """If any a/b/yyyy date has a > 12, it must be day-first (and vice versa)."""
    for raw in raw_dates:
        m = re.match(r"\s*(\d{1,2})[/-](\d{1,2})[/-]\d{2,4}", raw or "")
        if m:
            first, second = int(m.group(1)), int(m.group(2))
            if first > 12 and second <= 12:
                return True
            if second > 12 and first <= 12:
                return False
    return False


# --------------------------------------------------------------------------
# CSV structure detection
# --------------------------------------------------------------------------

_COLUMN_ALIASES: dict[str, list[str]] = {
    "date": ["date", "transaction date", "posted date", "posting date",
             "trans date", "value date", "booking date"],
    "description": ["description", "merchant", "payee", "name", "details",
                    "memo", "transaction", "narrative", "reference"],
    "amount": ["amount", "transaction amount", "value", "amt"],
    "debit": ["debit", "withdrawal", "withdrawals", "money out", "paid out",
              "outflow"],
    "credit": ["credit", "deposit", "deposits", "money in", "paid in",
               "inflow"],
}


def _detect_columns(headers: list[str]) -> dict[str, int]:
    normalized = [re.sub(r"[^a-z ]", "", h.lower()).strip() for h in headers]
    found: dict[str, int] = {}
    for role, aliases in _COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in normalized:
                found[role] = normalized.index(alias)
                break
    if "date" not in found or "description" not in found:
        raise ValueError(
            f"could not find date/description columns in headers: {headers!r}"
        )
    if "amount" not in found and "debit" not in found:
        raise ValueError(f"could not find an amount/debit column in headers: {headers!r}")
    return found


def _sniff_delimiter(first_line: str) -> str:
    counts = {d: first_line.count(d) for d in [",", ";", "\t", "|"]}
    best = max(counts, key=lambda d: counts[d])
    return best if counts[best] > 0 else ","


_NON_EXPENSE_KEYWORDS = (
    "payroll", "salary", "direct deposit", "refund", "rebate", "cashback",
    "cash back", "interest paid", "payment thank you", "payment received",
    "online payment", "transfer from", "e-transfer received",
)


def _read_rows(path: Path) -> tuple[list[str], list[list[str]]]:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "latin-1"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise ValueError(f"{path}: file is empty")
    # Some banks prepend account-summary lines before the real header.
    header_idx = 0
    for i, line in enumerate(lines[:10]):
        lowered = line.lower()
        if "date" in lowered and any(
            k in lowered for k in ("amount", "debit", "description", "merchant")
        ):
            header_idx = i
            break
    delimiter = _sniff_delimiter(lines[header_idx])
    reader = csv.reader(lines[header_idx:], delimiter=delimiter)
    rows = list(reader)
    return rows[0], rows[1:]


def parse_files(
    paths: list[str | Path],
    expenses: str = "auto",
    dayfirst: bool | None = None,
) -> ParseResult:
    """Parse one or more CSV exports into expense transactions.

    ``expenses`` is "negative", "positive", or "auto" (infer per file from
    the sign majority). Overlapping exports are de-duplicated across files.
    """
    if expenses not in {"auto", "negative", "positive"}:
        raise ValueError(f"expenses must be auto/negative/positive, got {expenses!r}")
    result = ParseResult()
    seen: dict[tuple, int] = {}

    for file_idx, path_like in enumerate(paths):
        path = Path(path_like)
        headers, rows = _read_rows(path)
        cols = _detect_columns(headers)
        result.files.append(str(path))

        raw_dates = [r[cols["date"]] if cols["date"] < len(r) else "" for r in rows]
        use_dayfirst = _infer_dayfirst(raw_dates) if dayfirst is None else dayfirst

        # First pass: collect signed amounts to infer the sign convention.
        staged: list[tuple[date, str, int]] = []
        for row in rows:
            result.rows_read += 1
            if len(row) <= max(cols.values()):
                result.rows_skipped += 1
                continue
            when = _parse_date(row[cols["date"]], use_dayfirst)
            description = row[cols["description"]].strip()
            if when is None or not description:
                result.rows_skipped += 1
                continue
            if "amount" in cols:
                signed = parse_amount(row[cols["amount"]])
            else:
                debit = parse_amount(row[cols["debit"]]) or 0
                credit = (
                    parse_amount(row[cols["credit"]]) or 0 if "credit" in cols else 0
                )
                # Debit column is money out; represent expenses as negative
                # so the sign logic below is uniform.
                signed = -abs(debit) if debit else (abs(credit) if credit else None)
            if signed is None or signed == 0:
                result.rows_skipped += 1
                continue
            staged.append((when, description, signed))

        if expenses == "auto":
            negatives = sum(1 for _, _, s in staged if s < 0)
            # Banks: expenses negative. Credit cards: charges positive.
            # Whichever sign dominates is almost always the spending side,
            # because statements contain far more purchases than deposits.
            expense_is_negative = negatives >= len(staged) / 2
        else:
            expense_is_negative = expenses == "negative"

        for when, description, signed in staged:
            is_expense = signed < 0 if expense_is_negative else signed > 0
            lowered = description.lower()
            if not is_expense or any(k in lowered for k in _NON_EXPENSE_KEYWORDS):
                continue
            key = (when, description.upper(), abs(signed))
            if key in seen and seen[key] != file_idx:
                result.duplicates_removed += 1
                continue
            seen.setdefault(key, file_idx)
            result.transactions.append(
                Transaction(
                    date=when,
                    description=description,
                    merchant=normalize_merchant(description),
                    amount_cents=abs(signed),
                )
            )

    result.transactions.sort(key=lambda t: (t.date, t.merchant))
    return result
