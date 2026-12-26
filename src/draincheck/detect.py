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
    Cadence("monthly", 30.44, 12, 26, 35, months=1, min_count=2),
    Cadence("quarterly", 91.3, 4, 80, 102, months=3, min_count=2),
    Cadence("every 6 months", 182.6, 2, 168, 197, months=6, min_count=2),
    Cadence("yearly", 365.25, 1, 340, 390, months=12, min_count=2),
]

_CATEGORY_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("streaming", ("netflix", "hulu", "disney", "youtube", "crave", "paramount",
                   "peacock", "hbo", "max", "prime video", "apple tv")),
    ("music", ("spotify", "apple music", "tidal", "deezer", "youtube music")),
    ("cloud storage", ("icloud", "google one", "dropbox", "onedrive", "backblaze")),
    ("software", ("adobe", "microsoft", "github", "notion", "jetbrains",
                  "1password", "lastpass", "nordvpn", "expressvpn", "chatgpt",
                  "claude", "openai", "anthropic", "linkedin")),
    ("fitness", ("gym", "fitness", "peloton", "strava", "yoga", "crossfit",
                 "goodlife", "fit4less")),
    ("news", ("nytimes", "newspaper", "economist", "globe and mail", "wsj",
              "washington post", "the athletic")),
    ("telecom", ("bell", "rogers", "telus", "videotron", "fido", "koodo",
                 "verizon", "t-mobile", "at&t", "internet", "wireless")),
    ("utilities", ("hydro", "electric", "enbridge", "energir", "gas co",
                   "water", "utility", "utilities")),
    ("insurance", ("insurance", "assurance", "assurances", "intact",
                   "desjardins", "geico", "progressive", "allstate")),
    ("housing", ("rent", "mortgage", "landlord", "property tax", "condo fee")),
    ("memberships", ("amazon prime", "costco", "dashpass", "uber one",
                     "walmart+", "instacart", "audible", "siriusxm")),
    ("gaming", ("playstation", "xbox", "nintendo", "steam", "ea play")),
    ("meal kits", ("hellofresh", "chefs plate", "goodfood", "blue apron")),
    ("transport", ("transit", "ttc", "stm", "opus", "presto", "compass card",
                   "parking", "407 etr", "toll")),
    ("bank fees", ("annual fee", "account fee", "monthly fee", "service charge",
                   "service fee", "package fee")),
    # Everyday spending: regular-looking, but not subscriptions. Listed last
    # so e.g. "Amazon" groceries don't shadow memberships above.
    ("groceries", ("loblaws", "sobeys", "metro", "iga", "provigo", "maxi",
                   "superstore", "safeway", "whole foods", "trader joe",
                   "grocery", "supermarket", "food basics", "freshco",
                   "no frills", "zehrs", "fortinos", "longo")),
    ("restaurants", ("mcdonald", "tim horton", "starbucks", "burger",
                     "restaurant", "pizza", "sushi", "cafe", "coffee",
                     "uber eats", "doordash", "skipthedishes", "subway",
                     "a&w", "wendy", "kfc", "taco")),
    ("fuel", ("shell", "esso", "petro-canada", "petro canada", "chevron",
              "husky", "ultramar", "circle k", "gas station", "fuel")),
    ("pharmacy", ("pharmaprix", "shoppers drug", "jean coutu", "pharmacy",
                  "cvs", "walgreens", "rexall", "brunet")),
]

_BILL_CATEGORIES = {"telecom", "utilities", "insurance", "housing",
                    "transport", "bank fees"}
_EVERYDAY_CATEGORIES = {"groceries", "restaurants", "fuel", "pharmacy"}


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
        if self.kind == "variable bill" and len(self.transactions) >= 4:
            # Seasonal bills (heating!) mislead at their latest amount;
            # annualize the trailing average instead.
            cutoff = self.last_date - timedelta(days=366)
            recent = [t.amount_cents for t in self.transactions
                      if t.date > cutoff] or [self.latest_cents]
            avg = sum(recent) / len(recent)
            return int(round(avg * self.cadence.periods_per_year))
        return int(round(self.latest_cents * self.cadence.periods_per_year))

    @property
    def monthly_equivalent_cents(self) -> int:
        return int(round(self.annualized_cents / 12))

    def price_changes(self) -> list[tuple[date, int, int]]:
        """(date, old_cents, new_cents) for each sustained price step.

        A step counts when the new level persists (at least two charges,
        or it is the latest charge) — one-off variations (FX wobble, a
        usage spike) are not price changes.
        """
        amounts = [t.amount_cents for t in self.transactions]
        changes: list[tuple[date, int, int]] = []
        level = amounts[0]
        i = 1
        while i < len(amounts):
            new = amounts[i]
            if new == level:
                i += 1
                continue
            persists = i == len(amounts) - 1 or amounts[i + 1] == new or (
                i + 2 < len(amounts)
                and statistics.median(amounts[i:i + 3]) == new
            )
            if persists and abs(new - level) >= 50 and abs(new - level) / level >= 0.03:
                changes.append((self.transactions[i].date, level, new))
                level = new
            i += 1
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
    # Everyday merchants (groceries, restaurants, fuel, pharmacy) can look
    # eerily regular — weekly shop, weekly fill-up — but they are not
    # subscriptions. Only an exact-amount, slower-than-weekly pattern
    # (e.g. a coffee-club reload) survives, at reduced confidence.
    everyday = category in _EVERYDAY_CATEGORIES
    if everyday and (cv > 0.02 or cadence.days < 26):
        return None

    confidence = 0.40 + 0.25 * consistency
    confidence += min(len(txs), 12) / 12 * 0.20
    confidence += max(0.0, 0.15 - cv * 0.25)
    # A tiny amount-band carved out of a merchant you use constantly
    # (groceries, coffee) is usually coincidence, not a subscription —
    # unless the amount is exact every time (a transit pass among rides).
    if merchant_total >= 12 and len(txs) / merchant_total < 0.3:
        if category == "other" and cv > 0.02:
            return None
        confidence -= 0.15
    if everyday:
        confidence -= 0.2
    # Few charges = tentative, however clean the pattern.
    if len(txs) == 2 and cadence.days < 168:
        confidence = min(confidence, 0.68)
    elif len(txs) == 3 and cadence.days < 80:
        confidence = min(confidence, 0.82)
    confidence = round(min(confidence, 0.99), 2)

    # Kind: variation explained by sustained price steps is still a
    # subscription; variation in the recent segment is what makes a
    # variable bill.
    recent = amounts[-6:]
    recent_cv = (statistics.pstdev(recent) / statistics.mean(recent)
                 if len(recent) > 1 and statistics.mean(recent) else 0.0)
    # Stepwise pricing: exact-amount runs separated by price steps.
    runs: list[list[int]] = [[amounts[0]]]
    for a in amounts[1:]:
        if a == runs[-1][-1]:
            runs[-1].append(a)
        else:
            runs.append([a])
    stepwise = len(runs) >= 2 and all(
        len(r) >= 2 or i == 0 or i == len(runs) - 1
        for i, r in enumerate(runs)
    ) and len(runs) <= max(2, len(amounts) // 2)
    variable = not stepwise and (cv > 0.12 or recent_cv > 0.12)
    if category in _BILL_CATEGORIES:
        kind = "variable bill" if variable else "recurring bill"
    elif variable:
        kind = "variable bill"
    else:
        kind = "subscription"

    next_expected = _next_expected(txs[-1].date, cadence)
    if cadence.months and len(txs) >= 3:
        # Month-end billing (Jan 31, Feb 28, Mar 31...) should predict the
        # next month-end, not drift to the 28th forever.
        anchor = statistics.mode([t.date.day for t in txs])
        if anchor >= 28:
            nxt = _add_months(txs[-1].date, cadence.months)
            last_day = calendar.monthrange(nxt.year, nxt.month)[1]
            next_expected = date(nxt.year, nxt.month, min(anchor, last_day))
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
        if kind == "variable bill":
            continue
        if old <= 100 and new > old * 3:
            continue  # trial conversion; flagged as such below
        pct = (new - old) / old * 100
        direction = "increased" if new > old else "decreased"
        series.flags.append(
            f"price {direction} {abs(pct):.0f}% on {when.isoformat()} "
            f"({_money(old)} → {_money(new)})"
        )
    # Paused and resumed: a gap of 2+ periods with charges after it.
    dates_sorted = [t.date for t in txs]
    for a, b in zip(dates_sorted, dates_sorted[1:]):
        if (b - a).days > cadence.days * 2.2 and cadence.days >= 26:
            series.flags.append(
                f"paused between {a.isoformat()} and {b.isoformat()}, "
                "then resumed"
            )
            break
    if len(txs) == 2 and cadence.days < 168:
        series.flags.append("only 2 charges so far — tentative")
    # Trial conversion: a tiny first charge, either in this series or as a
    # separate amount band from the same merchant just before it started.
    trial_cents = None
    if len(amounts) >= 3:
        rest_median = statistics.median(amounts[1:])
        if (amounts[0] <= 100 or amounts[0] <= rest_median * 0.2) and (
            rest_median > amounts[0] * 2
        ):
            trial_cents = amounts[0]
    if trial_cents is None and len(amounts) >= 4:
        # Intro pricing: first charges at <=60% of the eventual level.
        eventual = statistics.median(amounts[-3:])
        intro = [a for a in amounts if a <= eventual * 0.6]
        if intro and amounts[0] <= eventual * 0.6 and eventual > amounts[0] * 1.5:
            trial_cents = amounts[0]
    if trial_cents is None and merchant_txs and len(merchant_txs) <= len(txs) + 3:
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



def _merge_sequential(clusters: list[list[Transaction]]) -> list[list[Transaction]]:
    """Merge amount bands that run sequentially, not concurrently.

    Intro pricing ($3.99 for 3 months, then $7.99) or a >35% price jump
    splits into two amount bands, but the bands don't overlap in time and
    the seam is one cadence step — that's one subscription changing price,
    not two plans. Concurrent bands (two Apple plans) stay separate.
    """
    ordered = sorted(clusters, key=lambda c: c[0].date)
    merged: list[list[Transaction]] = []
    for cluster in ordered:
        if merged:
            prev = merged[-1]
            gap = (cluster[0].date - prev[-1].date).days
            overlap = cluster[0].date <= prev[-1].date
            if not overlap and 3 <= gap <= 400:
                combined = sorted(prev + cluster, key=lambda t: t.date)
                if _match_cadence(combined) is not None:
                    merged[-1] = combined
                    continue
        merged.append(cluster)
    return merged


def _split_interleaved(
    txs: list[Transaction],
) -> list[list[Transaction]] | None:
    """Split two interleaved same-merchant subscriptions, if present.

    Two monthly plans from one merchant at similar prices ($9.99 + $12.99)
    or the same price on different days (two people's Netflix, the 5th and
    the 20th) merge into one band that looks biweekly. Try partitions —
    by amount, by day-of-month phase, by duplicate dates — and accept a
    split only if both halves independently match a monthly-or-slower
    cadence.
    """
    if len(txs) < 6:
        return None

    def ok(part: list[Transaction]) -> bool:
        if len(part) < 3:
            return False
        matched = _match_cadence(part)
        return matched is not None and matched[0].days >= 26

    txs = sorted(txs, key=lambda t: t.date)
    candidates: list[tuple[list[Transaction], list[Transaction]]] = []
    # By amount: every split point between distinct amounts.
    amounts = sorted({t.amount_cents for t in txs})
    for lo, hi in zip(amounts, amounts[1:]):
        threshold = (lo + hi) / 2
        candidates.append((
            [t for t in txs if t.amount_cents <= threshold],
            [t for t in txs if t.amount_cents > threshold],
        ))
    # By day-of-month phase.
    for pivot in (10, 15, 20):
        candidates.append((
            [t for t in txs if t.date.day <= pivot],
            [t for t in txs if t.date.day > pivot],
        ))
    # Duplicate dates: two plans billed the same day — deal them out.
    by_date: dict[date, list[Transaction]] = {}
    for t in txs:
        by_date.setdefault(t.date, []).append(t)
    if sum(1 for v in by_date.values() if len(v) >= 2) >= 3:
        first, second = [], []
        for same_day in by_date.values():
            ordered = sorted(same_day, key=lambda t: t.amount_cents)
            first.append(ordered[0])
            second.extend(ordered[1:])
        candidates.append((first, second))

    # A clean monthly-or-slower combined series is one subscription with
    # price steps / seasonal amounts — never split it, unless duplicate
    # dates say two plans bill the same day.
    combined = _match_cadence(txs)
    dup_dates = len(txs) - len({t.date for t in txs})
    if combined is not None and combined[0].days >= 26 and dup_dates < 3:
        return None

    def anchored(part: list[Transaction]) -> bool:
        days = [t.date.day for t in part]
        return max(days) - min(days) <= 7

    for a, b in candidates:
        if not (a and b and ok(a) and ok(b)):
            continue
        # Interleaved plans overlap in time; sequential price levels don't.
        overlap_start = max(a[0].date, b[0].date)
        overlap_end = min(a[-1].date, b[-1].date)
        if (overlap_end - overlap_start).days < 60:
            continue
        amounts_differ = (
            abs(statistics.median([t.amount_cents for t in a])
                - statistics.median([t.amount_cents for t in b]))
            >= 100
        )
        # A genuine biweekly series also splits into monthly-looking halves,
        # but its halves drift through the month; two monthly plans anchor
        # to stable days-of-month.
        if amounts_differ or (anchored(a) and anchored(b)):
            return [sorted(a, key=lambda t: t.date),
                    sorted(b, key=lambda t: t.date)]
    return None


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
        clusters = _merge_sequential(_amount_clusters(txs))
        expanded: list[list[Transaction]] = []
        for cluster in clusters:
            split = _split_interleaved(cluster)
            expanded.extend(split if split else [cluster])
        for cluster in expanded:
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
