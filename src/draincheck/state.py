"""Local state snapshots and "what changed since last run" diffs.

DrainCheck is local-first: the state file is a plain JSON document on the
user's own machine holding one snapshot of the recurring charges found on
the previous run (merchant names, cadences, and amounts — nothing else).
On the next run, :func:`diff_snapshots` compares the saved snapshot with
the freshly detected series and reports what is new, what ended, and what
changed price.

Identity / matching design
--------------------------
A series has no durable ID in a bank export, so identity has to be
inferred from merchant + cadence + amount.  Two failure modes pull in
opposite directions:

* a price hike must keep matching the same series
  (Netflix $15.49 -> $17.99 is one subscription, not an ended one plus a
  new one), but
* two plans from the same merchant at the same cadence must not collide
  (Apple $2.99 and Apple $16.99 are different subscriptions, and so are
  $9.99 vs $12.99 plans).

No fixed amount bucket satisfies both perfectly: any bucket boundary can
be crossed by a small hike.  So this module uses two layers:

1. :func:`series_key` is a coarse, human-readable identity string:
   ``normalized-merchant|cadence|amount-bucket`` where the bucket is
   geometric (each bucket is ~25% wider than the previous), so bucket
   width scales with price.  $15.49 and $17.99 share a bucket; $2.99 vs
   $16.99 and $9.99 vs $12.99 do not.  The key is stored in the snapshot
   for debugging/inspection, but it is *not* trusted as exact identity.

2. :func:`diff_snapshots` does the real matching.  Old and new series are
   grouped by normalized merchant + cadence, and within each group pairs
   are assigned greedily by closest amount (smallest log-ratio first).
   Greedy closest-amount pairing keeps same-merchant plans from
   cross-matching (the $2.99 plan pairs with the new $3.49 charge, not
   the $16.99 one) and still matches a hike that crossed a bucket
   boundary in layer 1.  Pairs whose amounts differ by more than 2x are
   never matched: a $2.99 plan disappearing while a $16.99 plan appears
   is reported as ended + new, not as a 468% "price change".  (The flip
   side: a genuine >2x hike, or a cadence change such as monthly ->
   yearly, also surfaces as ended + new.  That is arguably clearer than
   a giant price-change line anyway.)

Greedy assignment is not a globally optimal matching, but groups are
tiny (a handful of plans per merchant) and closest-first is exactly the
behaviour wanted when one plan ends and a sibling plan's price moves.
"""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
from datetime import date
from pathlib import Path

from .detect import CADENCES, Series
from .report import money

__all__ = [
    "STATE_VERSION",
    "series_key",
    "snapshot",
    "save_state",
    "load_state",
    "diff_snapshots",
    "format_diff",
]

STATE_VERSION = 1

# Geometric amount-bucket factor for series_key (see module docstring).
_BUCKET_FACTOR = 1.25

# A matched pair may differ by at most this ratio; beyond it the pair is
# treated as one series ending and another starting.
_MAX_MATCH_RATIO = 2.0

# Price-change reporting thresholds (same as Series.price_changes()).
_PRICE_CHANGE_MIN_CENTS = 50
_PRICE_CHANGE_MIN_FRACTION = 0.03

_PERIODS_PER_YEAR = {c.name: c.periods_per_year for c in CADENCES}


# --------------------------------------------------------------------------
# Identity
# --------------------------------------------------------------------------

def _normalize(text: str) -> str:
    """Case/punctuation-insensitive form for identity comparisons."""
    return re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()


def _amount_bucket(latest_cents: int) -> int:
    """Geometric bucket index: each bucket spans a ~25% price range."""
    dollars = max(latest_cents, 1) / 100
    return math.floor(math.log(dollars) / math.log(_BUCKET_FACTOR))


def series_key(merchant: str, cadence_name: str, latest_cents: int) -> str:
    """Coarse stable identity for a series: ``merchant|cadence|bucket``.

    Tolerant of small price changes (the bucket is geometric, ~25% wide)
    while keeping differently-priced plans from the same merchant apart
    ($2.99 vs $16.99, $9.99 vs $12.99).  A hike that happens to cross a
    bucket boundary changes the key; :func:`diff_snapshots` therefore
    matches by greedy closest amount within merchant+cadence groups and
    does not rely on key equality alone.
    """
    return (
        f"{_normalize(merchant)}|{_normalize(cadence_name)}"
        f"|{_amount_bucket(latest_cents)}"
    )


def _group_key(merchant: str, cadence_name: str) -> tuple[str, str]:
    return (_normalize(merchant), _normalize(cadence_name))


# --------------------------------------------------------------------------
# Snapshot / persistence
# --------------------------------------------------------------------------

def _series_entry(s: Series) -> dict:
    return {
        "key": series_key(s.merchant, s.cadence.name, s.latest_cents),
        "merchant": s.merchant,
        "category": s.category,
        "kind": s.kind,
        "cadence": s.cadence.name,
        "status": s.status,
        "latest_cents": s.latest_cents,
        "annualized_cents": s.annualized_cents,
        "last_date": s.last_date.isoformat(),
        "next_expected": s.next_expected.isoformat(),
        "charges": len(s.transactions),
    }


def snapshot(series: list[Series], as_of: date) -> dict:
    """JSON-serializable snapshot of ``series`` as of ``as_of``.

    Entries are sorted by merchant/cadence/amount so the saved file is
    stable and diff-friendly between runs.
    """
    entries = [_series_entry(s) for s in series]
    entries.sort(
        key=lambda e: (e["merchant"].casefold(), e["cadence"], e["latest_cents"])
    )
    return {"version": STATE_VERSION, "as_of": as_of.isoformat(), "series": entries}


def save_state(path: str | Path, series: list[Series], as_of: date) -> None:
    """Write a snapshot of ``series`` to ``path`` as JSON, atomically.

    Parent directories are created as needed.  The file is written to a
    temporary sibling and renamed over ``path`` so an interrupted run
    cannot leave a half-written state file behind.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(snapshot(series, as_of), indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        dir=path.parent, prefix=path.name + ".", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        try:
            os.chmod(tmp_name, 0o600)  # merchant/amount history: owner-only
        except OSError:
            pass  # e.g. filesystems without POSIX modes
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _validate_state(data: object, source: str) -> dict:
    """Raise ValueError with a helpful message unless ``data`` is a
    well-formed snapshot of a supported version."""
    if not isinstance(data, dict):
        raise ValueError(
            f"State file {source} is corrupt: expected a JSON object, "
            f"got {type(data).__name__}. Delete it to start fresh."
        )
    version = data.get("version")
    if version != STATE_VERSION:
        raise ValueError(
            f"State file {source} has unsupported version {version!r} "
            f"(this DrainCheck understands version {STATE_VERSION}). "
            "Delete it to start fresh."
        )
    if not isinstance(data.get("as_of"), str):
        raise ValueError(
            f"State file {source} is corrupt: missing 'as_of' date. "
            "Delete it to start fresh."
        )
    entries = data.get("series")
    if not isinstance(entries, list):
        raise ValueError(
            f"State file {source} is corrupt: 'series' is not a list. "
            "Delete it to start fresh."
        )
    for entry in entries:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("merchant"), str)
            or not isinstance(entry.get("cadence"), str)
            or not isinstance(entry.get("latest_cents"), int)
            or isinstance(entry.get("latest_cents"), bool)
        ):
            raise ValueError(
                f"State file {source} is corrupt: malformed series entry "
                f"{entry!r}. Delete it to start fresh."
            )
    return data


def load_state(path: str | Path) -> dict | None:
    """Load a snapshot saved by :func:`save_state`.

    Returns ``None`` if the file does not exist yet (first run).  Raises
    ``ValueError`` with an explanatory message if the file exists but is
    corrupt or from an unsupported version.
    """
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError(
            f"State file {path} is corrupt (not valid JSON: {exc}). "
            "Delete it to start fresh."
        ) from exc
    return _validate_state(data, str(path))


# --------------------------------------------------------------------------
# Diffing
# --------------------------------------------------------------------------

def _old_entry_view(entry: dict) -> dict:
    """Normalize a snapshot entry, tolerating hand-built/older dicts."""
    cadence = entry.get("cadence") or entry.get("cadence_name") or ""
    latest = entry.get("latest_cents", 0)
    annualized = entry.get("annualized_cents")
    if not isinstance(annualized, int) or isinstance(annualized, bool):
        periods = _PERIODS_PER_YEAR.get(cadence, 12)
        annualized = int(round(latest * periods))
    return {
        "merchant": entry.get("merchant", ""),
        "category": entry.get("category", "other"),
        "kind": entry.get("kind", "subscription"),
        "cadence": cadence,
        "status": entry.get("status", "active"),
        "latest_cents": latest,
        "annualized_cents": annualized,
        "last_date": entry.get("last_date"),
        "next_expected": entry.get("next_expected"),
        "charges": entry.get("charges", 0),
    }


def _match(old_entries: list[dict], new_series: list[Series]):
    """Greedy closest-amount matching within merchant+cadence groups.

    Returns ``(pairs, unmatched_old_idx, unmatched_new_idx)`` where pairs
    are ``(old_index, new_index)`` into the given lists.
    """
    candidates: list[tuple[float, int, int, int]] = []
    for oi, old in enumerate(old_entries):
        for ni, new in enumerate(new_series):
            if _group_key(old["merchant"], old["cadence"]) != _group_key(
                new.merchant, new.cadence.name
            ):
                continue
            old_cents, new_cents = old["latest_cents"], new.latest_cents
            if old_cents <= 0 or new_cents <= 0:
                if old_cents != new_cents:
                    continue
                cost = 0.0
            else:
                ratio = new_cents / old_cents
                if ratio > _MAX_MATCH_RATIO or ratio < 1 / _MAX_MATCH_RATIO:
                    continue
                cost = abs(math.log(ratio))
            # Closest relative amount first; absolute gap and indices make
            # ties deterministic.
            candidates.append((cost, abs(new_cents - old_cents), oi, ni))
    candidates.sort()

    pairs: list[tuple[int, int]] = []
    used_old: set[int] = set()
    used_new: set[int] = set()
    for _cost, _gap, oi, ni in candidates:
        if oi in used_old or ni in used_new:
            continue
        used_old.add(oi)
        used_new.add(ni)
        pairs.append((oi, ni))
    unmatched_old = [i for i in range(len(old_entries)) if i not in used_old]
    unmatched_new = [i for i in range(len(new_series)) if i not in used_new]
    return pairs, unmatched_old, unmatched_new


def _is_price_change(old_cents: int, new_cents: int) -> bool:
    diff = abs(new_cents - old_cents)
    return (
        diff >= _PRICE_CHANGE_MIN_CENTS
        and old_cents > 0
        and diff / old_cents >= _PRICE_CHANGE_MIN_FRACTION
    )


def _sort_key(entry: dict):
    return (entry["merchant"].casefold(), entry["cadence"], entry["latest_cents"])


def diff_snapshots(old: dict, new_series: list[Series], as_of: date) -> dict:
    """Compare a previous snapshot with the current series.

    Returns a JSON-serializable dict::

        {
          "previous_as_of": "2026-11-01",
          "as_of": "2026-12-01",
          "new":           [entry, ...],   # absent before, present now
          "ended":         [entry, ...],   # was active/overdue, now
                                           # ended or absent
          "price_changes": [{merchant, cadence, old_cents, new_cents,
                             latest_cents, annualized_cents, ...}, ...],
          "renewed":       [entry, ...],   # matched and charged again
                                           # since the previous snapshot
          "unchanged_count": int,          # matched, still going, no
                                           # reportable price change
          "annual_delta_cents": int,       # change in annualized
                                           # run-rate (active/overdue)
        }

    Every entry carries at least ``merchant``, ``cadence``,
    ``latest_cents`` and ``annualized_cents``.  Notes on classification:

    * A newly discovered series that has already ended is still listed
      under ``new`` (with ``status == "ended"``) but does not count
      toward ``annual_delta_cents``.
    * A series that was ``ended`` in the snapshot and is charging again
      is listed under ``new`` with ``"resumed": True``.
    * A series already ``ended`` in the snapshot and still ended/absent
      is not reported again.
    * ``annual_delta_cents`` is the exact change in annualized run-rate
      of active/overdue series, so it also reflects sub-threshold price
      movements that are not listed under ``price_changes``.
    """
    if not old:
        raise ValueError(
            "diff_snapshots needs a previous snapshot; on the first run "
            "(load_state returned None) just save_state instead."
        )
    if "version" in old and old["version"] != STATE_VERSION:
        raise ValueError(
            f"Unsupported state version {old['version']!r} "
            f"(expected {STATE_VERSION})."
        )
    old_entries = [_old_entry_view(e) for e in old.get("series", [])]
    pairs, unmatched_old, unmatched_new = _match(old_entries, new_series)

    new_list: list[dict] = []
    ended_list: list[dict] = []
    price_changes: list[dict] = []
    renewed: list[dict] = []
    unchanged_count = 0

    for oi, ni in pairs:
        prev = old_entries[oi]
        cur = new_series[ni]
        cur_entry = _series_entry(cur)
        was_live = prev["status"] != "ended"
        is_live = cur.status != "ended"

        if was_live and not is_live:
            ended_list.append({**cur_entry, "previous_latest_cents": prev["latest_cents"]})
            continue
        if not was_live and is_live:
            new_list.append({**cur_entry, "resumed": True})
            continue
        if not is_live:
            continue  # ended then, ended now: already known, stay quiet

        # Live in both snapshots.
        if _is_price_change(prev["latest_cents"], cur.latest_cents):
            price_changes.append(
                {
                    **cur_entry,
                    "old_cents": prev["latest_cents"],
                    "new_cents": cur.latest_cents,
                    "previous_annualized_cents": prev["annualized_cents"],
                    "annual_delta_cents": (
                        cur.annualized_cents - prev["annualized_cents"]
                    ),
                }
            )
        else:
            unchanged_count += 1

        prev_last = prev.get("last_date")
        if prev_last and cur.last_date.isoformat() > prev_last:
            renewed.append({**cur_entry, "previous_last_date": prev_last})

    for ni in unmatched_new:
        new_list.append(_series_entry(new_series[ni]))

    for oi in unmatched_old:
        prev = old_entries[oi]
        if prev["status"] != "ended":
            ended_list.append(dict(prev))

    old_run_rate = sum(
        e["annualized_cents"] for e in old_entries if e["status"] != "ended"
    )
    new_run_rate = sum(
        s.annualized_cents for s in new_series if s.status != "ended"
    )

    return {
        "previous_as_of": old.get("as_of", ""),
        "as_of": as_of.isoformat(),
        "new": sorted(new_list, key=_sort_key),
        "ended": sorted(ended_list, key=_sort_key),
        "price_changes": sorted(price_changes, key=_sort_key),
        "renewed": sorted(renewed, key=_sort_key),
        "unchanged_count": unchanged_count,
        "annual_delta_cents": new_run_rate - old_run_rate,
    }


# --------------------------------------------------------------------------
# Formatting
# --------------------------------------------------------------------------

def _signed_money(cents: int) -> str:
    return f"+{money(cents)}" if cents > 0 else money(cents)


def format_diff(diff: dict | None) -> str:
    """Human-readable terminal section for a diff from diff_snapshots().

    Returns ``""`` for ``None``/empty input (e.g. first run, nothing to
    compare against).
    """
    if not diff:
        return ""
    previous = diff.get("previous_as_of")
    header = (
        f"Since your last check ({previous}):"
        if previous
        else "Since your last check:"
    )
    lines = [header]

    new_list = diff.get("new") or []
    ended_list = diff.get("ended") or []
    price_changes = diff.get("price_changes") or []
    renewed = diff.get("renewed") or []

    for entry in new_list:
        label = "New"
        if entry.get("resumed"):
            label = "New (resumed)"
        elif entry.get("status") == "ended":
            label = "New (already ended)"
        lines.append(
            f"  • {label}: {entry['merchant']} — "
            f"{money(entry['latest_cents'])} {entry['cadence']} "
            f"({money(entry['annualized_cents'])}/year)"
        )
    for entry in ended_list:
        lines.append(
            f"  • Ended: {entry['merchant']} — "
            f"{money(entry['latest_cents'])} {entry['cadence']} "
            f"(was {money(entry['annualized_cents'])}/year)"
        )
    for entry in price_changes:
        delta = entry.get("annual_delta_cents")
        suffix = f" ({_signed_money(delta)}/year)" if delta is not None else ""
        lines.append(
            f"  • Price change: {entry['merchant']} — "
            f"{money(entry['old_cents'])} → {money(entry['new_cents'])} "
            f"{entry['cadence']}{suffix}"
        )

    if not (new_list or ended_list or price_changes):
        lines.append(
            "  No changes — your recurring charges look the same as "
            "last time."
        )
    if renewed:
        names = ", ".join(entry["merchant"] for entry in renewed)
        lines.append(f"  • Charged again: {names}")
    unchanged = diff.get("unchanged_count") or 0
    if unchanged:
        lines.append(f"  • {unchanged} unchanged")
    if "annual_delta_cents" in diff:
        lines.append(
            "  Net annual change: "
            f"{_signed_money(diff['annual_delta_cents'])}/year"
        )
    return "\n".join(lines)
