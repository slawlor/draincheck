"""Terminal, JSON, and self-contained HTML reports."""

from __future__ import annotations

import html
import json

from .cancel import cancellation_hint
from .detect import Series


def money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    return f"{sign}${abs(cents) / 100:,.2f}"


def series_to_dict(s: Series) -> dict:
    return {
        "merchant": s.merchant,
        "category": s.category,
        "kind": s.kind,
        "cadence": s.cadence.name,
        "status": s.status,
        "confidence": s.confidence,
        "charges": len(s.transactions),
        "first_date": s.first_date.isoformat(),
        "last_date": s.last_date.isoformat(),
        "latest_cents": s.latest_cents,
        "total_spent_cents": s.total_cents,
        "annualized_cents": s.annualized_cents,
        "monthly_equivalent_cents": s.monthly_equivalent_cents,
        "next_expected": s.next_expected.isoformat(),
        "flags": s.flags,
        "cancellation_hint": cancellation_hint(s.merchant),
    }


def to_json(series: list[Series], summary: dict, diff: dict | None = None) -> str:
    payload: dict = {
        "summary": summary,
        "series": [series_to_dict(s) for s in series],
    }
    if diff is not None:
        payload["changes_since_last_run"] = diff
    return json.dumps(payload, indent=2)


def _table(rows: list[list[str]], headers: list[str]) -> str:
    widths = [
        max(len(headers[i]), *(len(r[i]) for r in rows)) if rows else len(headers[i])
        for i in range(len(headers))
    ]

    def fmt(row: list[str]) -> str:
        return "  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row))

    lines = [fmt(headers), "  ".join("-" * w for w in widths)]
    lines.extend(fmt(r) for r in rows)
    return "\n".join(lines)


def to_text(series: list[Series], summary: dict,
            diff_text: str = "") -> str:
    active = [s for s in series if s.status != "ended"]
    ended = [s for s in series if s.status == "ended"]
    out: list[str] = []
    out.append(f"DrainCheck — recurring charges as of {summary['as_of']}")
    out.append("=" * 60)
    out.append(
        f"{summary['active_count']} active recurring charges: "
        f"{money(summary['active_monthly_equivalent_cents'])}/month equivalent, "
        f"{money(summary['active_annualized_cents'])}/year"
    )
    out.append(
        f"  subscriptions {money(summary['subscriptions_annualized_cents'])}/yr · "
        f"bills {money(summary['bills_annualized_cents'])}/yr"
    )
    out.append("")

    if active:
        rows = [
            [
                s.merchant,
                s.kind,
                s.cadence.name,
                money(s.latest_cents),
                money(s.annualized_cents),
                s.next_expected.isoformat(),
                f"{s.confidence:.0%}",
            ]
            for s in active
        ]
        out.append(
            _table(
                rows,
                ["Merchant", "Type", "Cadence", "Latest", "Per year",
                 "Next expected", "Conf."],
            )
        )
        out.append("")

    flags: list[str] = []
    for s in series:
        flags.extend(f"{s.merchant}: {f}" for f in s.flags)
    flags.extend(summary["duplicate_flags"])
    if flags:
        out.append("Worth a look:")
        out.extend(f"  • {f}" for f in flags)
        out.append("")

    if ended:
        out.append("Possibly ended (not counted above):")
        for s in ended:
            out.append(
                f"  • {s.merchant} — {money(s.latest_cents)} {s.cadence.name}, "
                f"last charged {s.last_date.isoformat()}"
            )
        out.append("")

    hints = [
        (s.merchant, cancellation_hint(s.merchant))
        for s in active if s.kind == "subscription"
    ]
    hints = [(m, h) for m, h in hints if h]
    if hints:
        out.append("If you want out:")
        out.extend(f"  • {m}: {h}" for m, h in hints)
        out.append("")

    if diff_text:
        out.append(diff_text.rstrip())
        out.append("")

    if not series:
        out.append("No recurring charges detected. A longer export "
                   "(6–12 months) gives the detector more to work with.")
    out.append("Analyzed locally. Nothing left this machine.")
    return "\n".join(out)


def to_html(series: list[Series], summary: dict) -> str:
    active = [s for s in series if s.status != "ended"]
    ended = [s for s in series if s.status == "ended"]

    def row(s: Series) -> str:
        hint = cancellation_hint(s.merchant)
        flag_lines = list(s.flags) + ([f"Cancel: {hint}"] if hint else [])
        flags = "<br>".join(html.escape(f) for f in flag_lines)
        return (
            "<tr>"
            f"<td><strong>{html.escape(s.merchant)}</strong>"
            f"<div class='sub'>{html.escape(s.category)} · {html.escape(s.kind)}</div></td>"
            f"<td>{html.escape(s.cadence.name)}</td>"
            f"<td class='num'>{money(s.latest_cents)}</td>"
            f"<td class='num'>{money(s.annualized_cents)}</td>"
            f"<td>{s.next_expected.isoformat()}</td>"
            f"<td class='num'>{s.confidence:.0%}</td>"
            f"<td class='flags'>{flags}</td>"
            "</tr>"
        )

    dup = "".join(
        f"<li>{html.escape(f)}</li>" for f in summary["duplicate_flags"]
    )
    ended_rows = "".join(
        f"<li>{html.escape(s.merchant)} — {money(s.latest_cents)} "
        f"{html.escape(s.cadence.name)}, last charged {s.last_date.isoformat()}</li>"
        for s in ended
    )
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DrainCheck report — {html.escape(summary['as_of'])}</title>
<style>
 body{{font-family:system-ui,-apple-system,sans-serif;margin:2rem auto;max-width:960px;
      padding:0 1rem;color:#1a1a1a;background:#fff}}
 h1{{font-size:1.5rem}} .cards{{display:flex;gap:1rem;flex-wrap:wrap}}
 .card{{border:1px solid #ddd;border-radius:10px;padding:1rem 1.25rem;min-width:180px}}
 .card .big{{font-size:1.6rem;font-weight:700}} .sub{{color:#666;font-size:.85rem}}
 table{{border-collapse:collapse;width:100%;margin-top:1rem}}
 th,td{{text-align:left;padding:.5rem .6rem;border-bottom:1px solid #e5e5e5;vertical-align:top}}
 .num{{text-align:right;font-variant-numeric:tabular-nums}}
 .flags{{color:#8a5a00;font-size:.9rem}} footer{{color:#666;margin-top:2rem;font-size:.9rem}}
 @media (prefers-color-scheme:dark){{body{{background:#141414;color:#eee}}
  .card{{border-color:#333}} th,td{{border-color:#2c2c2c}} .sub,footer{{color:#999}}}}
</style></head><body>
<h1>DrainCheck — recurring charges</h1>
<p class="sub">As of {html.escape(summary['as_of'])} · analyzed locally, nothing uploaded</p>
<div class="cards">
 <div class="card"><div class="big">{summary['active_count']}</div>
  <div class="sub">active recurring charges</div></div>
 <div class="card"><div class="big">{money(summary['active_monthly_equivalent_cents'])}/mo</div>
  <div class="sub">monthly equivalent</div></div>
 <div class="card"><div class="big">{money(summary['active_annualized_cents'])}/yr</div>
  <div class="sub">annualized ({money(summary['subscriptions_annualized_cents'])} subscriptions ·
  {money(summary['bills_annualized_cents'])} bills)</div></div>
</div>
<table><thead><tr><th>Merchant</th><th>Cadence</th><th class="num">Latest</th>
<th class="num">Per year</th><th>Next expected</th><th class="num">Conf.</th>
<th>Notes</th></tr></thead>
<tbody>{''.join(row(s) for s in active)}</tbody></table>
{f'<h2>Worth a look</h2><ul>{dup}</ul>' if dup else ''}
{f'<h2>Possibly ended</h2><ul>{ended_rows}</ul>' if ended_rows else ''}
<footer>Generated by DrainCheck. Detection is heuristic — verify before cancelling
anything. This is not financial advice.</footer>
</body></html>
"""
