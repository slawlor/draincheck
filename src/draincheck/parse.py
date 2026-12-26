"""Parsing bank/credit-card exports and normalizing merchant names.

Everything here is deliberately dependency-free and forgiving: real bank
exports disagree about column names (in English *and* French), date formats,
delimiters, decimal separators, and whether expenses are positive or
negative. DrainCheck's job is to absorb that mess. CSV, OFX, and QIF are
supported; format is detected from file content, not just extension.
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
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
    refunds_netted: int = 0
    pending_skipped: int = 0
    files: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------
# Merchant normalization
# --------------------------------------------------------------------------

# Leading processor / channel prefixes, stripped repeatedly. Anchored at the
# start so e.g. "SQ *SQ *COFFEE" collapses and a merchant containing "POS"
# mid-name is untouched.
_PROCESSOR_PREFIXES = [
    "SQ *", "TST*", "DD *", "PAYPAL *", "PP*", "POS ", "DEBIT ",
    "CHECKCARD ", "VISA DEBIT ", "VISA ", "MASTERCARD ", "RECURRING ",
    "AUTOPAY ", "AUTO PAY ", "BILL PAY ", "ONLINE ", "WWW.",
    "INTERAC PURCHASE ", "INTERAC ", "PRE-AUTHORIZED DEBIT ",
    "PREAUTHORIZED DEBIT ", "PRE-AUTHORISED DEBIT ", "PAD ",
    "DIRECT DEBIT ", "ACH DEBIT ", "ACH ", "EFT ", "POS PURCHASE ",
    "PURCHASE ", "DEBIT CARD PURCHASE ", "CARD PURCHASE ",
]

# (regex, canonical display name). Specific first; word boundaries prevent
# "NETFLIXX" or "CAMPBELL" matching. Matching runs on accent-stripped,
# uppercased text.
_CANONICAL: list[tuple[str, str]] = [
    (r"AMAZON PRIME|AMZN PRIME|PRIME VIDEO", "Amazon Prime"),
    (r"AMAZON|AMZN", "Amazon"),
    (r"NETFLIX", "Netflix"),
    (r"SPOTIFY", "Spotify"),
    (r"HULU", "Hulu"),
    (r"DISNEY\+?|DISNEYPLUS", "Disney+"),
    (r"HBO MAX|\bMAX\.COM\b", "Max"),
    (r"PARAMOUNT\+?", "Paramount+"),
    (r"\bCRAVE\b", "Crave"),
    (r"YOUTUBE|GOOGLE \*YOUTUBE", "YouTube"),
    (r"GOOGLE ONE|GOOGLE STORAGE", "Google One"),
    (r"GOOGLE", "Google"),
    (r"APPLE TV", "Apple TV+"),
    (r"APPLE MUSIC", "Apple Music"),
    (r"ICLOUD|APPLE", "Apple"),
    (r"MICROSOFT|XBOX|MSFT", "Microsoft"),
    (r"ADOBE", "Adobe"),
    (r"UBER ?\* ?EATS|UBEREATS", "Uber Eats"),
    (r"UBER", "Uber"),
    (r"LYFT", "Lyft"),
    (r"DOORDASH", "DoorDash"),
    (r"SKIP ?THE ?DISHES", "SkipTheDishes"),
    (r"PELOTON", "Peloton"),
    (r"STRAVA", "Strava"),
    (r"DROPBOX", "Dropbox"),
    (r"NOTION", "Notion"),
    (r"GITHUB", "GitHub"),
    (r"NYTIMES|NEW YORK TIMES", "NYTimes"),
    (r"GLOBE AND MAIL", "Globe and Mail"),
    (r"THE ECONOMIST|ECONOMIST", "The Economist"),
    (r"CHATGPT|OPENAI", "ChatGPT"),
    (r"CLAUDE|ANTHROPIC", "Claude"),
    (r"1PASSWORD", "1Password"),
    (r"LASTPASS", "LastPass"),
    (r"NORDVPN", "NordVPN"),
    (r"EXPRESSVPN", "ExpressVPN"),
    (r"PLAYSTATION", "PlayStation"),
    (r"NINTENDO", "Nintendo"),
    (r"STEAM ?GAMES|STEAMPOWERED|\bSTEAM\b", "Steam"),
    (r"AUDIBLE", "Audible"),
    (r"SIRIUS ?XM|SIRIUSXM", "SiriusXM"),
    (r"LINKEDIN", "LinkedIn"),
    (r"PATREON", "Patreon"),
    (r"TIDAL", "Tidal"),
    (r"DEEZER", "Deezer"),
    (r"COSTCO", "Costco"),
    (r"WALMART", "Walmart"),
    (r"HYDRO[- ]?QUEBEC", "Hydro-Québec"),
    (r"HYDRO ONE", "Hydro One"),
    (r"BELL CANADA|BELL MOBILITY|\bBELL\b", "Bell"),
    (r"ROGERS", "Rogers"),
    (r"TELUS", "Telus"),
    (r"VIDEOTRON", "Vidéotron"),
    (r"FIDO", "Fido"),
    (r"KOODO", "Koodo"),
    (r"GOODLIFE", "GoodLife Fitness"),
    (r"FIT4LESS", "Fit4Less"),
    (r"PLANET FITNESS", "Planet Fitness"),
    (r"HELLO ?FRESH", "HelloFresh"),
    (r"CHEF'?S PLATE", "Chefs Plate"),
    (r"INSTACART", "Instacart"),
    (r"DASH ?PASS", "DashPass"),
]

_NOISE_WORDS = {
    "COM", "CA", "INC", "LLC", "LTD", "LTEE", "CORP", "BILL", "PAYMENT",
    "PURCHASE", "RECURRING", "SUBSCRIPTION", "MEMBERSHIP", "ONLINE", "WWW",
    "STORE", "THE", "AND", "DE", "DU", "DES", "LA", "LE",
}

_REGION_CODES = {
    "AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK",
    "YT", "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI",
    "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN",
    "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH",
    "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA",
    "WV", "WI", "WY", "DC", "CAN", "USA",
}

_ACRONYMS = {"TD", "RBC", "CIBC", "BMO", "HBO", "A&W", "KFC", "LCBO", "SAQ",
             "ATM", "NSF", "GST", "HST", "QST", "PST"}


def _strip_accents(text: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(ch)
    )


def normalize_merchant(description: str) -> str:
    """Turn a raw statement description into a stable merchant name.

    >>> normalize_merchant("SQ *BLUE BOTTLE #4821")
    'Blue Bottle'
    >>> normalize_merchant("NETFLIX.COM")
    'Netflix'
    >>> normalize_merchant("APPLE.COM/BILL")
    'Apple'
    >>> normalize_merchant("CAFÉ DÉPÔT")
    'Cafe Depot'
    """
    text = _strip_accents(description).upper().strip()
    changed = True
    while changed:
        changed = False
        for prefix in _PROCESSOR_PREFIXES:
            if text.startswith(prefix):
                text = text[len(prefix):].lstrip(" *")
                changed = True
    padded = f" {text} "
    for pattern, canonical in _CANONICAL:
        if re.search(rf"(?<![A-Z0-9])(?:{pattern})(?![A-Z0-9])", padded):
            return canonical
    # Drop phone numbers, long reference codes, and store numbers.
    text = re.sub(r"\b\d{3}[-. ]\d{3}[-. ]\d{4}\b", " ", text)
    text = re.sub(r"#\s*\d+", " ", text)
    text = re.sub(
        r"\b[A-Z0-9]*\d[A-Z0-9]*\b",
        lambda m: " " if len(m.group()) >= 5 else m.group(),
        text,
    )
    text = re.sub(r"[^A-Z&' ]+", " ", text)
    words = [w for w in text.split() if w not in _NOISE_WORDS and len(w) > 1]
    while len(words) > 2 and words[-1] in _REGION_CODES:
        words.pop()
    if not words:
        return description.strip().title() or "Unknown"
    return " ".join(
        w if w in _ACRONYMS else w.capitalize()
        for w in words[:4]
    )


# --------------------------------------------------------------------------
# Amount and date parsing
# --------------------------------------------------------------------------

def parse_amount(raw: str) -> int | None:
    """Parse a money string to signed cents. None if unparseable.

    Handles North American (1,234.56) and European (1.234,56 / 12,99 /
    1 234,56) formats, currency symbols/codes, parentheses negatives,
    trailing minus, and CR/DR suffixes.

    >>> parse_amount("1.234,56"), parse_amount("12,99"), parse_amount("(42.00)")
    (123456, 1299, -4200)
    """
    if raw is None:
        return None
    text = str(raw).strip().replace("\xa0", " ").replace("\u202f", " ")
    if not text:
        return None
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1].strip()
    upper = text.upper()
    if upper.endswith("CR"):
        negative = True
        text = text[:-2]
    elif upper.endswith("DR"):
        text = text[:-2]
    text = text.strip()
    if text.endswith("-"):
        negative = True
        text = text[:-1]
    if text.startswith("+"):
        text = text[1:]
    elif text.startswith("-"):
        negative = True
        text = text[1:]
    # Keep digits and separators; drop currency symbols/codes/spaces.
    text = re.sub(r"[^0-9.,]", "", text.replace(" ", ""))
    if not text or not any(ch.isdigit() for ch in text):
        return None
    if "." in text and "," in text:
        # Whichever separator comes last is the decimal separator.
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        head, _, tail = text.rpartition(",")
        if len(tail) == 2 or (len(tail) == 1 and "," not in head):
            text = head.replace(",", "") + "." + tail  # decimal comma
        else:
            text = text.replace(",", "")  # thousands separators
    elif text.count(".") > 1:
        head, _, tail = text.rpartition(".")
        text = head.replace(".", "") + "." + tail
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    cents = int((abs(value) * 100).to_integral_value(rounding=ROUND_HALF_UP))
    return -cents if negative else cents


_DATE_FORMATS = [
    "%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d",
    "%b %d %Y", "%B %d %Y", "%d %b %Y", "%d %B %Y",
    "%d-%b-%Y", "%d-%B-%Y", "%b %d %y", "%d %b %y",
    "%a %b %d %Y", "%A %B %d %Y", "%a %d %b %Y",
    "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S",
]


def _parse_date(raw: str, dayfirst: bool) -> date | None:
    text = str(raw).strip()
    if not text:
        return None
    if re.fullmatch(r"\d{10}(\d{3})?", text):  # epoch seconds / millis
        stamp = int(text) / (1000 if len(text) == 13 else 1)
        try:
            return datetime.fromtimestamp(stamp, tz=timezone.utc).date()
        except (OverflowError, OSError, ValueError):
            return None
    text = re.sub(r"\s+\d{1,2}:\d{2}(:\d{2})?\s*(AM|PM)?$", "", text, flags=re.I)
    text = text.replace(",", " ").strip()
    text = re.sub(r"\s+", " ", text)
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    slash = ["%d/%m/%Y", "%m/%d/%Y"] if dayfirst else ["%m/%d/%Y", "%d/%m/%Y"]
    dash = ["%d-%m-%Y", "%m-%d-%Y"] if dayfirst else ["%m-%d-%Y", "%d-%m-%Y"]
    dot = ["%d.%m.%Y", "%m.%d.%Y"] if dayfirst else ["%m.%d.%Y", "%d.%m.%Y"]
    two = ["%d/%m/%y", "%m/%d/%y"] if dayfirst else ["%m/%d/%y", "%d/%m/%y"]
    for fmt in slash + dash + dot + two:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _infer_dayfirst(raw_dates: list[str]) -> bool:
    """If any a/b/yyyy date has a > 12, it must be day-first (and vice versa)."""
    for raw in raw_dates:
        m = re.match(r"\s*(\d{1,2})[/.-](\d{1,2})[/.-]\d{2,4}", raw or "")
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
             "trans date", "value date", "booking date", "date de transaction",
             "date d operation", "date operation"],
    "description": ["description", "merchant", "payee", "name", "details",
                    "memo", "transaction", "narrative", "reference",
                    "libelle", "description 1", "description1"],
    "description2": ["description 2", "description2", "memo 2", "details 2"],
    "amount": ["amount", "transaction amount", "value", "amt", "montant",
               "cad", "usd", "amount cad", "amount usd", "montant cad"],
    "debit": ["debit", "withdrawal", "withdrawals", "money out", "paid out",
              "outflow", "retrait", "retraits", "debit montant"],
    "credit": ["credit", "deposit", "deposits", "money in", "paid in",
               "inflow", "depot", "depots", "credit montant"],
    "status": ["status", "state", "etat"],
}


def _normalize_header(header: str) -> str:
    text = _strip_accents(header).lower()
    text = re.sub(r"[^a-z0-9 ]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _detect_columns(headers: list[str]) -> dict[str, int]:
    normalized = [_normalize_header(h) for h in headers]
    found: dict[str, int] = {}
    for role, aliases in _COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in normalized:
                found[role] = normalized.index(alias)
                break
    if "date" not in found or "description" not in found:
        raise ValueError(
            f"could not find date/description columns in headers: {headers!r}. "
            "Expected a bank/card transaction export with columns like "
            "Date, Description, Amount (or Debit/Credit)."
        )
    if "amount" not in found and "debit" not in found:
        raise ValueError(
            f"could not find an amount/debit column in headers: {headers!r}. "
            "Expected Amount, or Debit/Credit columns."
        )
    return found


def _sniff_delimiter(line: str) -> str:
    counts = {d: line.count(d) for d in [",", ";", "\t", "|"]}
    best = max(counts, key=lambda d: counts[d])
    return best if counts[best] > 0 else ","


# Rows that are never a subscription, whatever their sign: income, refunds,
# card payments, internal transfers, interest/fees charged by the bank.
_NON_EXPENSE_PATTERNS = [
    r"payroll", r"\bsalary\b", r"direct deposit", r"\brefund\b", r"rebate",
    r"cash ?back", r"interest (paid|earned|credit)", r"payment thank you",
    r"payment received", r"merci.*paiement", r"paiement recu",
    r"credit card payment", r"card payment", r"payment to .*(visa|mastercard|amex|american express)",
    r"(visa|mastercard|amex) payment", r"bill payment.*(visa|mastercard|amex)",
    r"transfer (to|from) (savings|chequing|checking|own|my )",
    r"internal transfer", r"transfer between accounts",
    r"e-?transfer (received|deposit)", r"interac.*(received|recu)",
    r"cheque deposit", r"check deposit", r"\bdeposit\b.*\batm\b",
    r"^deposit\b", r"mobile deposit", r"eft deposit", r"deposit from",
    r"interest charge", r"cash advance fee", r"late (payment )?fee",
    r"\bnsf fee\b", r"overdraft fee", r"returned payment fee",
    r"opening balance", r"closing balance", r"balance forward",
]
_NON_EXPENSE_RE = re.compile("|".join(_NON_EXPENSE_PATTERNS), re.I)


def _is_non_expense(description: str) -> bool:
    return bool(_NON_EXPENSE_RE.search(_strip_accents(description)))


def _decode(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def _read_csv_rows(path: Path) -> tuple[list[str], list[list[str]], bool]:
    """Return (headers, data rows, dayfirst_hint) for a CSV export.

    Handles preamble lines before the header, quoted fields containing
    commas/newlines, and headerless exports (e.g. TD's
    date,description,debit,credit,balance with no header row).
    """
    text = _decode(path.read_bytes())
    if not text.strip():
        raise ValueError(f"{path}: file is empty — export transactions from "
                         "your bank/card and try again")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    header_idx = None
    for i, line in enumerate(lines[:15]):
        lowered = _strip_accents(line).lower()
        if "date" in lowered and any(
            k in lowered
            for k in ("amount", "debit", "description", "merchant",
                      "montant", "retrait", "libelle")
        ):
            header_idx = i
            break
    if header_idx is None:
        # Headerless? First line should start with a parseable date.
        first_fields = next(csv.reader([lines[0]],
                                       delimiter=_sniff_delimiter(lines[0])))
        if len(first_fields) >= 3 and (
            _parse_date(first_fields[0], False)
            or _parse_date(first_fields[0], True)
        ):
            delimiter = _sniff_delimiter(lines[0])
            rows = [r for r in csv.reader(io.StringIO(text),
                                          delimiter=delimiter) if any(r)]
            if len(rows[0]) >= 5:
                headers = ["Date", "Description", "Debit", "Credit", "Balance"]
            elif len(rows[0]) == 4:
                headers = ["Date", "Description", "Debit", "Credit"]
            else:
                headers = ["Date", "Description", "Amount"]
            return headers, rows, False
        raise ValueError(
            f"{path}: could not find a header row (looked for Date + "
            "Description/Amount columns). Is this a transaction export? "
            "CSV, OFX, and QIF exports are supported."
        )
    delimiter = _sniff_delimiter(lines[header_idx])
    # Parse from the header line onward with a real CSV reader so quoted
    # fields containing commas or newlines survive.
    body = "\n".join(text.splitlines()[_line_offset(text, lines[header_idx]):])
    rows = [r for r in csv.reader(io.StringIO(body), delimiter=delimiter)
            if any(cell.strip() for cell in r)]
    if not rows:
        raise ValueError(f"{path}: no transaction rows found")
    headers = rows[0]
    lowered_headers = [_normalize_header(h) for h in headers]
    # Monzo exports are DD/MM/YYYY; French headers imply day-first too.
    dayfirst_hint = (
        "transaction id" in lowered_headers and "local amount" in lowered_headers
    ) or any(h in lowered_headers for h in ("montant", "retrait", "libelle"))
    return headers, rows[1:], dayfirst_hint


def _line_offset(text: str, target_line: str) -> int:
    for i, line in enumerate(text.splitlines()):
        if line.strip() == target_line.strip():
            return i
    return 0


def _stage_csv(path: Path, dayfirst: bool | None = None) -> tuple[list[tuple[date, str, int]], ParseResult]:
    headers, rows, dayfirst_hint = _read_csv_rows(path)
    cols = _detect_columns(headers)
    partial = ParseResult()
    raw_dates = [r[cols["date"]] if cols["date"] < len(r) else "" for r in rows]
    use_dayfirst = (_infer_dayfirst(raw_dates) or dayfirst_hint) if dayfirst is None else dayfirst

    staged: list[tuple[date, str, int]] = []
    for row in rows:
        partial.rows_read += 1
        if len(row) <= max(cols.values()):
            partial.rows_skipped += 1
            continue
        if "status" in cols and row[cols["status"]].strip().lower() in {
            "pending", "processing", "en attente",
        }:
            partial.pending_skipped += 1
            continue
        when = _parse_date(row[cols["date"]], use_dayfirst)
        description = row[cols["description"]].strip()
        if "description2" in cols and row[cols["description2"]].strip():
            description = f"{description} {row[cols['description2']].strip()}"
        if when is None or not description:
            partial.rows_skipped += 1
            continue
        if "amount" in cols:
            signed = parse_amount(row[cols["amount"]])
        else:
            debit = parse_amount(row[cols["debit"]]) or 0
            credit = parse_amount(row[cols["credit"]]) or 0 if "credit" in cols else 0
            signed = -abs(debit) if debit else (abs(credit) if credit else None)
        if signed is None or signed == 0:
            partial.rows_skipped += 1
            continue
        staged.append((when, description, signed))
    return staged, partial


def _infer_expense_is_negative(staged: list[tuple[date, str, int]]) -> bool:
    """Decide the sign convention, ignoring rows that can't be expenses.

    Payroll, refunds, and card payments would otherwise outvote the actual
    purchases in short exports. Banks: expenses negative. Credit cards:
    charges positive.
    """
    votes = [(d, s) for _, d, s in staged if not _is_non_expense(d)]
    if not votes:
        votes = [(d, s) for _, d, s in staged]
    negatives = sum(1 for _, s in votes if s < 0)
    return negatives >= len(votes) / 2


def parse_files(
    paths: list[str | Path],
    expenses: str = "auto",
    dayfirst: bool | None = None,
) -> ParseResult:
    """Parse one or more CSV/OFX/QIF exports into expense transactions.

    ``expenses`` is "negative", "positive", or "auto" (infer per file from
    the sign majority of plausible expense rows). Overlapping exports are
    de-duplicated across files; full refunds net out their original charge.
    """
    if expenses not in {"auto", "negative", "positive"}:
        raise ValueError(f"expenses must be auto/negative/positive, got {expenses!r}")
    result = ParseResult()
    seen: dict[tuple, int] = {}

    for file_idx, path_like in enumerate(paths):
        path = Path(path_like)
        if not path.exists():
            raise ValueError(f"{path}: no such file")
        text = _decode(path.read_bytes())
        suffix = path.suffix.lower()

        # OFX/QIF: detected by content (extensions lie), parsed by ofx.py.
        from .ofx import looks_like_ofx, looks_like_qif, parse_ofx_text, parse_qif_text

        if suffix in {".ofx", ".qfx"} or looks_like_ofx(text):
            txs = parse_ofx_text(text)
            result.files.append(str(path))
            result.rows_read += len(txs)
            _absorb(result, seen, file_idx, txs)
            continue
        if suffix == ".qif" or looks_like_qif(text):
            txs = parse_qif_text(text)
            result.files.append(str(path))
            result.rows_read += len(txs)
            _absorb(result, seen, file_idx, txs)
            continue

        staged, partial = _stage_csv(path, dayfirst=dayfirst)
        result.files.append(str(path))
        result.rows_read += partial.rows_read
        result.rows_skipped += partial.rows_skipped
        result.pending_skipped += partial.pending_skipped

        expense_is_negative = (
            _infer_expense_is_negative(staged)
            if expenses == "auto"
            else expenses == "negative"
        )

        expenses_out: list[Transaction] = []
        refunds: list[tuple[date, str, int]] = []
        for when, description, signed in staged:
            is_expense = signed < 0 if expense_is_negative else signed > 0
            if _is_non_expense(description):
                # Refunds still matter: they net out their original charge.
                if not is_expense and re.search(r"refund|rebate|remboursement",
                                                description, re.I):
                    refunds.append((when, description, abs(signed)))
                continue
            if not is_expense:
                # Money back in: remember it in case it refunds a charge.
                refunds.append((when, description, abs(signed)))
                continue
            expenses_out.append(
                Transaction(
                    date=when,
                    description=description,
                    merchant=normalize_merchant(description),
                    amount_cents=abs(signed),
                )
            )

        # Net full refunds: same merchant, same amount, within 60 days after
        # the charge. A refunded charge is not a subscription payment.
        for refund_date, refund_desc, refund_cents in refunds:
            refund_merchant = normalize_merchant(refund_desc)
            for tx in sorted(expenses_out, key=lambda t: t.date, reverse=True):
                if (
                    tx.merchant == refund_merchant
                    and tx.amount_cents == refund_cents
                    and 0 <= (refund_date - tx.date).days <= 60
                ):
                    expenses_out.remove(tx)
                    result.refunds_netted += 1
                    break

        _absorb(result, seen, file_idx, expenses_out)

    result.transactions.sort(key=lambda t: (t.date, t.merchant))
    return result



def _absorb(
    result: ParseResult,
    seen: dict[tuple, int],
    file_idx: int,
    txs: list[Transaction],
) -> None:
    for tx in txs:
        if _is_non_expense(tx.description):
            continue
        key = (tx.date, tx.description.upper(), tx.amount_cents)
        if key in seen and seen[key] != file_idx:
            result.duplicates_removed += 1
            continue
        seen.setdefault(key, file_idx)
        result.transactions.append(tx)
