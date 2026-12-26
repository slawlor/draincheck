"""Detect recurring charges: cadence, price changes, trials, renewals."""

from __future__ import annotations

import calendar
import statistics
from dataclasses import dataclass, field
from datetime import date, timedelta

from .parse import Transaction


@dataclass(frozen=True)
class Cadence:
    name: str
    days: float  # typical interval
    periods_per_year: float
    low: float  # acceptable interval range (days)
    high: float
    months: int = 0  # if set, advance by calendar months instead of days
    min_count: int = 3


CADENCES = [
    Cadence("weekly", 7, 52, 5, 9, min_count=4),
    Cadence("every 2 weeks", 14, 26, 11, 17, min_count=4),
    Cadence("every 4 weeks", 28, 13, 25, 30),
    Cadence("monthly", 30.44, 12, 26, 35, months=1),
    Cadence("quarterly", 91.3, 4, 80, 102, months=3),
    Cadence("every 6 months", 182.6, 2, 168, 197, months=6, min_count=2),
    Cadence("yearly", 365.25, 1, 340, 390, months=12, min_count=2),
]

_CATEGORY_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("streaming", ("netflix", "hulu", "disney", "youtube", "crave", "paramount",
                   "peacock", "hbo", "max.com", "prime video", "apple tv")),
    ("music", ("spotify", "apple music", "tidal", "deezer", "youtube music")),
    ("cloud storage", ("icloud", "google one", "dropbox", "onedrive", "backblaze")),
    ("software", ("adobe", "microsoft", "github", "notion", "jetbrains",
                  "1password", "lastpass", "nordvpn", "expressvpn")),
    ("fitness", ("gym", "fitness", "peloton", "strava", "yoga", "crossfit")),
    ("news", ("nytimes", "newspaper", "economist", "globe and mail", "wsj",
              "washington post", "the athletic")),
    ("telecom", ("bell", "rogers", "telus", "videotron", "fido", "koodo",
                 "verizon", "t-mobile", "at&t", "internet", "wireless")),
    ("utilities", ("hydro", "electric", "enbridge", "energir", "gas co",
                   "water", "utility", "utilities")),
    ("insurance", ("insurance", "assurance", "intact", "desjardins", "geico",
                   "progressive", "allstate")),
    ("housing", ("rent", "mortgage", "landlord", "property tax")),
    ("memberships", ("amazon prime", "costco", "dashpass", "uber one",
                     "walmart+", "instacart")),
    ("gaming", ("playstation", "xbox", "nintendo", "steam", "ea play")),
]

_BILL_CATEGORIES = {"telecom", "utilities", "insurance", "housing"}


def categorize(merchant: str) -> str:
    lowered = merchant.lower()
    for category, keywords in _CATEGORY_KEYWORDS:
        if any(k in lowered for k in keywords):
            return category
    return "other"


@dataclass
class Series:
    merchant: str
    category: str
    kind: str  # "subscription" | "recurring bill" | "variable bill"
    cadence: Cadence
    transactions: list[Transaction]
    confidence: float
    next_expected: date
    status: str  # "active" | "overdue" | "ended"
    flags: list[str] = field(default_factory=list)

    @property
    def first_date(self) -> date:
        return self.transactions[0].date

    @property
    def last_date(self) -> date:
        return self.transactions[-1].date

    @property
    def latest_cents(self) -> int:
        return self.transactions[-1].amount_cents

    @property
    def total_cents(self) -> int:
        return sum(t.amount_cents for t in self.transactions)

    @property
    def annualized_cents(self) -> int:
        return int(round(self.latest_cents * self.cadence.periods_per_year))

    @property
    def monthly_equivalent_cents(self) -> int:
        return int(round(self.annualized_cents / 12))

    def price_changes(self) -> list[tuple[date, int, int]]:
        """(date, old_cents, new_cents) for each sustained price step."""
        changes = []
        amounts = [t.amount_cents for t in self.transactions]
        for i in range(1, len(amounts)):
            old, new = amounts[i - 1], amounts[i]
            if new != old and abs(new - old) >= 50 and abs(new - old) / old >= 0.03:
                # Only count it if the new price sticks (or is the latest).
                rest = amounts[i:]
                if statistics.median(rest) == new or i == len(amounts) - 1:
                    changes.append((self.transactions[i].date, old, new))
        return changes


def _add_months(when: date, months: int) -> date:
    month = when.month - 1 + months
    year = when.year + month // 12
    month = month % 12 + 1
    day = min(when.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _next_expected(last: date, cadence: Cadence) -> date:
    if cadence.months:
        return _add_months(last, cadence.months)
    return last + timedelta(days=round(cadence.days))


def _amount_clusters(txs: list[Transaction]) -> list[list[Transaction]]:
    """Split one merchant's charges into amount bands.

    This separates e.g. a $2.99 cloud plan and a $16.99 TV plan billed by
    the same merchant, while keeping gradual price hikes in one band.
    """
    ordered = sorted(txs, key=lambda t: t.amount_cents)
    clusters: list[list[Transaction]] = [[ordered[0]]]
    for tx in ordered[1:]:
        prev = clusters[-1][-1].amount_cents
        if tx.amount_cents > prev * 1.35 and tx.amount_cents - prev > 300:
            clusters.append([tx])
        else:
            clusters[-1].append(tx)
    return [sorted(c, key=lambda t: t.date) for c in clusters]


def _interval_consistent(interval: int, cadence: Cadence) -> bool:
    if cadence.low <= interval <= cadence.high:
        return True
    # One missed payment: roughly two periods.
    return cadence.low * 2 <= interval <= cadence.high * 2 and cadence.days >= 26


def _match_cadence(txs: list[Transaction]) -> tuple[Cadence, float] | None:
    dates = sorted({t.date for t in txs})
    if len(dates) < 2:
        return None
    intervals = [(b - a).days for a, b in zip(dates, dates[1:])]
    median_interval = statistics.median(intervals)

    best: tuple[Cadence, float] | None = None
    for cadence in CADENCES:
        if len(txs) < cadence.min_count:
            continue
        if not (cadence.low * 0.9 <= median_interval <= cadence.high * 1.1):
            continue
        consistent = sum(1 for i in intervals if _interval_consistent(i, cadence))
        score = consistent / len(intervals)
        if score < 0.6:
            continue
        # Monthly vs every-4-weeks: a stable day-of-month means monthly.
        if cadence.name in {"monthly", "every 4 weeks"}:
            days_of_month = [d.day for d in dates]
            anchor_spread = max(days_of_month) - min(days_of_month)
            if cadence.name == "monthly" and anchor_spread > 6 and median_interval <= 29:
                score -= 0.25
            if cadence.name == "every 4 weeks" and anchor_spread <= 4:
                score -= 0.25
        if best is None or score > best[1]:
            best = (cadence, score)
    return best


def _evaluate(
    merchant: str,
    txs: list[Transaction],
    as_of: date,
    merchant_total: int = 0,
    merchant_txs: list[Transaction] | None = None,
) -> Series | None:
    matched = _match_cadence(txs)
    if matched is None:
        return None
    cadence, consistency = matched

    amounts = [t.amount_cents for t in txs]
    mean = statistics.mean(amounts)
    cv = (statistics.pstdev(amounts) / mean) if mean and len(amounts) > 1 else 0.0
    category = categorize(merchant)
    # Wildly varying amounts at a regular cadence are usually groceries or
    # fuel, not a subscription — unless it's a known bill category.
    if cv > 0.65 and category not in _BILL_CATEGORIES:
        return None

    confidence = 0.40 + 0.25 * consistency
    confidence += min(len(txs), 12) / 12 * 0.20
    confidence += max(0.0, 0.15 - cv * 0.25)
    # A tiny amount-band carved out of a merchant you use constantly
    # (groceries, coffee) is usually coincidence, not a subscription.
    if merchant_total >= 12 and len(txs) / merchant_total < 0.3:
        if category == "other":
            return None
        confidence -= 0.15
    confidence = round(min(confidence, 0.99), 2)

    if category in _BILL_CATEGORIES:
        kind = "variable bill" if cv > 0.12 else "recurring bill"
    elif cv > 0.12:
        kind = "variable bill"
    else:
        kind = "subscription"

    next_expected = _next_expected(txs[-1].date, cadence)
    grace = max(7, cadence.days * 0.35)
    if as_of <= next_expected + timedelta(days=grace):
        status = "active"
    elif as_of <= next_expected + timedelta(days=cadence.days):
        status = "overdue"
    else:
        status = "ended"

    series = Series(
        merchant=merchant,
        category=category,
        kind=kind,
        cadence=cadence,
        transactions=txs,
        confidence=confidence,
        next_expected=next_expected,
        status=status,
    )

    for when, old, new in series.price_changes():
        if new > old and kind != "variable bill":
            pct = (new - old) / old * 100
            series.flags.append(
                f"price increased {pct:.0f}% on {when.isoformat()} "
                f"({_money(old)} → {_money(new)})"
            )
    # Trial conversion: a tiny first charge, either in this series or as a
    # separate amount band from the same merchant just before it started.
    trial_cents = None
    if len(amounts) >= 3:
        rest_median = statistics.median(amounts[1:])
        if (amounts[0] <= 100 or amounts[0] <= rest_median * 0.2) and (
            rest_median > amounts[0] * 2
        ):
            trial_cents = amounts[0]
    if trial_cents is None and merchant_txs:
        median_amount = statistics.median(amounts)
        for tx in merchant_txs:
            gap = (txs[0].date - tx.date).days
            if 0 < gap <= 62 and tx.amount_cents <= max(100, median_amount * 0.2):
                trial_cents = tx.amount_cents
    if trial_cents is not None:
        series.flags.append(
            f"started as a {_money(trial_cents)} trial/intro, "
            f"now {_money(series.latest_cents)}"
        )
    if status == "ended":
        series.flags.append(
            f"no charge since {series.last_date.isoformat()} — "
            "possibly cancelled or ended"
        )
    elif status == "overdue":
        series.flags.append(
            f"expected around {next_expected.isoformat()} but not seen yet"
        )
    if (
        status == "active"
        and cadence.days >= 80
        and 0 <= (next_expected - as_of).days <= 45
    ):
        series.flags.append(
            f"{cadence.name} renewal of about {_money(series.latest_cents)} "
            f"expected {next_expected.isoformat()}"
        )
    return series


def detect_series(
    transactions: list[Transaction],
    as_of: date | None = None,
    min_confidence: float = 0.55,
) -> list[Series]:
    """Find recurring-charge series in expense transactions."""
    if not transactions:
        return []
    as_of = as_of or max(t.date for t in transactions)
    by_merchant: dict[str, list[Transaction]] = {}
    for tx in transactions:
        by_merchant.setdefault(tx.merchant, []).append(tx)

    found: list[Series] = []
    for merchant, txs in by_merchant.items():
        if len(txs) < 2:
            continue
        for cluster in _amount_clusters(txs):
            if len(cluster) < 2:
                continue
            series = _evaluate(
                merchant, cluster, as_of,
                merchant_total=len(txs), merchant_txs=txs,
            )
            if series and series.confidence >= min_confidence:
                found.append(series)

    found.sort(key=lambda s: -s.annualized_cents)
    return found


def _money(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def summarize(series: list[Series], as_of: date) -> dict:
    """Headline numbers + cross-series flags (possible duplicates etc.)."""
    active = [s for s in series if s.status != "ended"]
    ended = [s for s in series if s.status == "ended"]

    duplicate_flags: list[str] = []
    by_category: dict[str, list[Series]] = {}
    for s in active:
        if s.category != "other":
            by_category.setdefault(s.category, []).append(s)
    for category, group in sorted(by_category.items()):
        merchants = sorted({s.merchant for s in group})
        if len(merchants) > 1:
            duplicate_flags.append(
                f"{len(merchants)} active {category} services "
                f"({', '.join(merchants)}) — worth checking for overlap"
            )

    hikes = []
    for s in active:
        if s.kind == "variable bill":
            continue
        for when, old, new in s.price_changes():
            if new > old:
                hikes.append(
                    {
                        "merchant": s.merchant,
                        "date": when.isoformat(),
                        "old_cents": old,
                        "new_cents": new,
                        "annual_impact_cents": int(
                            round((new - old) * s.cadence.periods_per_year)
                        ),
                    }
                )

    return {
        "as_of": as_of.isoformat(),
        "active_count": len(active),
        "ended_count": len(ended),
        "active_annualized_cents": sum(s.annualized_cents for s in active),
        "active_monthly_equivalent_cents": sum(
            s.monthly_equivalent_cents for s in active
        ),
        "subscriptions_annualized_cents": sum(
            s.annualized_cents for s in active if s.kind == "subscription"
        ),
        "bills_annualized_cents": sum(
            s.annualized_cents for s in active if s.kind != "subscription"
        ),
        "price_hikes": hikes,
        "duplicate_flags": duplicate_flags,
    }
