"""iCalendar (.ics) export of upcoming recurring-charge renewals.

One all-day VEVENT is emitted per expected occurrence of each active or
overdue series, expanding the series' cadence out to a horizon.  Amounts
and dates are estimates based on the latest observed charge; the export
is deterministic for a given input (DTSTAMP comes from ``as_of``, never
the wall clock), so re-exporting unchanged data produces identical bytes
and calendar clients can de-duplicate on the stable UIDs.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from .detect import Series
from .report import money

__all__ = ["to_ics"]

_MAX_EVENTS_PER_SERIES = 60


def _escape_text(text: str) -> str:
    """Escape a TEXT value per RFC 5545 section 3.3.11."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\\", "\\\\")
    text = text.replace(";", "\\;").replace(",", "\\,")
    return text.replace("\n", "\\n")


def _fold(line: str) -> list[str]:
    """Fold a content line to at most 75 octets per physical line.

    Continuation lines start with a single space (RFC 5545 section 3.1),
    which counts toward the 75-octet budget.  Folding never splits a
    multi-byte UTF-8 character.
    """
    if len(line.encode("utf-8")) <= 75:
        return [line]
    chunks: list[str] = []
    current = ""
    budget = 75  # first line; continuations get 74 after the leading space
    used = 0
    for char in line:
        width = len(char.encode("utf-8"))
        if used + width > budget:
            chunks.append(current)
            current = char
            used = width
            budget = 74
        else:
            current += char
            used += width
    chunks.append(current)
    return [chunks[0]] + [" " + chunk for chunk in chunks[1:]]


def _days_in_month(year: int, month: int) -> int:
    if month == 12:
        return 31
    return (date(year, month + 1, 1) - date(year, month, 1)).days


def _add_months(anchor: date, months: int) -> date:
    """``anchor`` shifted by ``months``, clamping the day to month length.

    Always computed from the original anchor so a Jan 31 monthly series
    yields Feb 28 then Mar 31, rather than drifting to Mar 28.
    """
    total = anchor.month - 1 + months
    year = anchor.year + total // 12
    month = total % 12 + 1
    day = min(anchor.day, _days_in_month(year, month))
    return date(year, month, day)


def _occurrences(series: Series, horizon_end: date) -> list[date]:
    """Expected charge dates from ``next_expected`` through ``horizon_end``.

    The first occurrence is ``next_expected`` itself, even when it is
    already past (an overdue charge that has not been seen yet is exactly
    what the calendar entry is for).  Ended series are filtered out by
    the caller; in the detection pipeline an active/overdue series'
    ``next_expected`` is never more than about one cadence in the past.
    """
    cadence = series.cadence
    start = series.next_expected
    dates: list[date] = []
    if cadence.months:
        step = 0
        while len(dates) < _MAX_EVENTS_PER_SERIES:
            when = _add_months(start, step * cadence.months)
            if when > horizon_end:
                break
            dates.append(when)
            step += 1
    else:
        interval = round(cadence.days)
        when = start
        while len(dates) < _MAX_EVENTS_PER_SERIES and when <= horizon_end:
            dates.append(when)
            if interval <= 0:  # degenerate cadence: emit one event only
                break
            when += timedelta(days=interval)
    return dates


def _uid(series: Series, when: date, latest_cents: int) -> str:
    """Stable, unique UID derived from merchant, date, amount, cadence.

    Amount and cadence are included so two plans billed by the same
    merchant on the same day (e.g. a $2.99 and a $16.99 Apple plan) do
    not collide.  No randomness: the same series always exports the
    same UIDs.
    """
    slug = re.sub(r"[^a-z0-9]+", "-", series.merchant.lower()).strip("-")
    cadence_slug = re.sub(r"[^a-z0-9]+", "-", series.cadence.name.lower())
    cadence_slug = cadence_slug.strip("-")
    return (
        f"{slug or 'merchant'}-{when:%Y%m%d}-{latest_cents}"
        f"-{cadence_slug}@draincheck"
    )


def _event_lines(
    series: Series, when: date, dtstamp: str, latest_cents: int,
    annualized_cents: int,
) -> list[str]:
    summary = f"{series.merchant} renewal (~{money(latest_cents)})"
    description_lines = [
        f"{series.cadence.name} {series.kind} · category: {series.category}",
        f"Latest charge: {money(latest_cents)}",
        f"Annualized: ~{money(annualized_cents)}/year",
    ]
    if series.status == "overdue":
        description_lines.append(
            "Status: overdue — expected charge not seen yet."
        )
    description_lines.extend(series.flags)
    description_lines.append(
        "Detected by DrainCheck; amount and date are estimates."
    )
    return [
        "BEGIN:VEVENT",
        f"UID:{_uid(series, when, latest_cents)}",
        f"DTSTAMP:{dtstamp}",
        f"DTSTART;VALUE=DATE:{when:%Y%m%d}",
        # All-day DTEND is exclusive: the day after the charge.
        f"DTEND;VALUE=DATE:{when + timedelta(days=1):%Y%m%d}",
        f"SUMMARY:{_escape_text(summary)}",
        "DESCRIPTION:" + _escape_text("\n".join(description_lines)),
        "END:VEVENT",
    ]


def to_ics(
    series: list[Series], as_of: date, horizon_days: int = 370
) -> str:
    """Render upcoming renewals for ``series`` as an iCalendar string.

    Active and overdue series are expanded occurrence by occurrence from
    their ``next_expected`` date up to ``as_of + horizon_days``
    (inclusive), capped at 60 events per series; ended series are
    skipped.  Events are sorted by date.  The result uses CRLF line
    endings throughout, as RFC 5545 requires.
    """
    horizon_end = as_of + timedelta(days=horizon_days)
    dtstamp = f"{as_of:%Y%m%d}T000000Z"

    events: list[tuple[date, str, list[str]]] = []
    for item in series:
        if item.status == "ended":
            continue
        if item.transactions:
            latest_cents = item.latest_cents
            annualized_cents = item.annualized_cents
        else:  # defensive: a hand-built series with no charges yet
            latest_cents = 0
            annualized_cents = 0
        for when in _occurrences(item, horizon_end):
            events.append((
                when,
                item.merchant.lower(),
                _event_lines(item, when, dtstamp, latest_cents,
                             annualized_cents),
            ))
    events.sort(key=lambda event: (event[0], event[1]))

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//DrainCheck//EN",
        "CALSCALE:GREGORIAN",
    ]
    for _, _, event_lines in events:
        lines.extend(event_lines)
    lines.append("END:VCALENDAR")

    physical: list[str] = []
    for line in lines:
        physical.extend(_fold(line))
    return "\r\n".join(physical) + "\r\n"
