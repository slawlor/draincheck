"""Command-line interface.

Exit codes: 0 = analysis completed (even if nothing recurring was found),
2 = input/usage error (unreadable or unrecognized file, bad option value).
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from . import __version__
from .calendar import to_ics
from .detect import detect_series, summarize
from .parse import parse_files
from .report import to_html, to_json, to_text
from .state import diff_snapshots, format_diff, load_state, save_state


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="draincheck",
        description=(
            "Find the subscriptions quietly draining your bank account — "
            "from a CSV, OFX, or QIF export, entirely on your machine. "
            "No bank login, no upload, no account."
        ),
        epilog=(
            "Export 6–12 months of transactions from your bank or card, "
            "then:  draincheck statement.csv\n"
            "Run it monthly with --state to see what changed since last "
            "time. Exit codes: 0 = analyzed, 2 = input/usage error."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "files", nargs="+",
        help="transaction export(s) to analyze (CSV, OFX/QFX, or QIF; "
             "multiple files are merged and overlaps de-duplicated)",
    )
    parser.add_argument(
        "--expenses",
        choices=["auto", "negative", "positive"],
        default="auto",
        help="sign convention for expenses in CSV files "
             "(default: auto-detect per file)",
    )
    parser.add_argument(
        "--dayfirst",
        action="store_true",
        help="interpret ambiguous CSV dates as DD/MM/YYYY",
    )
    parser.add_argument(
        "--as-of",
        metavar="YYYY-MM-DD",
        help="analyze as of this date (default: last transaction date)",
    )
    parser.add_argument(
        "--min-confidence",
        type=float,
        default=0.55,
        metavar="0..1",
        help="hide series below this confidence (default: 0.55)",
    )
    parser.add_argument("--json", metavar="PATH", help="also write a JSON report")
    parser.add_argument(
        "--html", metavar="PATH",
        help="also write a self-contained HTML report",
    )
    parser.add_argument(
        "--ics", metavar="PATH",
        help="also write an iCalendar (.ics) file of upcoming renewals",
    )
    parser.add_argument(
        "--state", metavar="PATH",
        help="remember this run in a local state file and, on later runs, "
             "report what changed since last time (new subscriptions, "
             "price hikes, ended charges)",
    )
    parser.add_argument(
        "--no-update-state", action="store_true",
        help="with --state: show changes but don't overwrite the state file",
    )
    parser.add_argument("--version", action="version",
                        version=f"draincheck {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not 0.0 <= args.min_confidence <= 1.0:
        print("draincheck: --min-confidence must be between 0 and 1",
              file=sys.stderr)
        return 2
    try:
        parsed = parse_files(
            args.files,
            expenses=args.expenses,
            dayfirst=True if args.dayfirst else None,
        )
    except (OSError, ValueError) as exc:
        print(f"draincheck: {exc}", file=sys.stderr)
        return 2

    if not parsed.transactions:
        print(
            "draincheck: no expense transactions found in "
            f"{', '.join(args.files)}. Check the file is a transaction "
            "export (CSV/OFX/QIF) covering a few months, or try "
            "--expenses positive/negative if the sign convention was "
            "misread.",
            file=sys.stderr,
        )
        return 2

    try:
        as_of = (
            date.fromisoformat(args.as_of)
            if args.as_of
            else max(t.date for t in parsed.transactions)
        )
    except ValueError:
        print(f"draincheck: --as-of must be YYYY-MM-DD, got {args.as_of!r}",
              file=sys.stderr)
        return 2

    series = detect_series(
        parsed.transactions, as_of=as_of, min_confidence=args.min_confidence
    )
    summary = summarize(series, as_of)

    diff = None
    diff_text = ""
    if args.state:
        try:
            previous = load_state(args.state)
        except ValueError as exc:
            print(f"draincheck: {exc}", file=sys.stderr)
            return 2
        if previous is not None:
            diff = diff_snapshots(previous, series, as_of)
            diff_text = format_diff(diff)

    print(to_text(series, summary, diff_text=diff_text))
    notes = []
    if parsed.duplicates_removed:
        notes.append(f"{parsed.duplicates_removed} duplicate rows from "
                     "overlapping exports ignored")
    if parsed.refunds_netted:
        notes.append(f"{parsed.refunds_netted} refunded charge(s) netted out")
    if parsed.pending_skipped:
        notes.append(f"{parsed.pending_skipped} pending row(s) skipped")
    if notes:
        print(f"\n({'; '.join(notes)}.)")

    try:
        if args.json:
            Path(args.json).write_text(to_json(series, summary, diff),
                                       encoding="utf-8")
            print(f"JSON report written to {args.json}", file=sys.stderr)
        if args.html:
            Path(args.html).write_text(to_html(series, summary),
                                       encoding="utf-8")
            print(f"HTML report written to {args.html}", file=sys.stderr)
        if args.ics:
            Path(args.ics).write_text(to_ics(series, as_of),
                                      encoding="utf-8", newline="")
            print(f"Calendar written to {args.ics}", file=sys.stderr)
        if args.state and not args.no_update_state:
            save_state(args.state, series, as_of)
            print(f"State saved to {args.state} — next run with --state "
                  "will show what changed.", file=sys.stderr)
    except OSError as exc:
        print(f"draincheck: could not write output: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
