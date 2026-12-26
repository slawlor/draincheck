"""Command-line interface."""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from . import __version__
from .detect import detect_series, summarize
from .parse import parse_files
from .report import to_html, to_json, to_text


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="draincheck",
        description=(
            "Find the subscriptions quietly draining your bank account — "
            "from a CSV export, entirely on your machine. No bank login, "
            "no upload, no account."
        ),
        epilog=(
            "Export 6–12 months of transactions as CSV from your bank or "
            "card, then:  draincheck statement.csv"
        ),
    )
    parser.add_argument("files", nargs="+", help="CSV export(s) to analyze")
    parser.add_argument(
        "--expenses",
        choices=["auto", "negative", "positive"],
        default="auto",
        help="sign convention for expenses (default: auto-detect per file)",
    )
    parser.add_argument(
        "--dayfirst",
        action="store_true",
        help="interpret ambiguous dates as DD/MM/YYYY",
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
        "--html", metavar="PATH", help="also write a self-contained HTML report"
    )
    parser.add_argument("--version", action="version", version=f"draincheck {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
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
            "draincheck: no expense transactions found. Check the file is a "
            "transaction export, or try --expenses positive/negative.",
            file=sys.stderr,
        )
        return 2

    as_of = (
        date.fromisoformat(args.as_of)
        if args.as_of
        else max(t.date for t in parsed.transactions)
    )
    series = detect_series(
        parsed.transactions, as_of=as_of, min_confidence=args.min_confidence
    )
    summary = summarize(series, as_of)

    print(to_text(series, summary))
    if parsed.duplicates_removed:
        print(
            f"\n({parsed.duplicates_removed} duplicate rows from overlapping "
            "exports were ignored.)"
        )
    if args.json:
        Path(args.json).write_text(to_json(series, summary), encoding="utf-8")
        print(f"JSON report written to {args.json}", file=sys.stderr)
    if args.html:
        Path(args.html).write_text(to_html(series, summary), encoding="utf-8")
        print(f"HTML report written to {args.html}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
