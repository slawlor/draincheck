# DrainCheck

**Find the subscriptions quietly draining your bank account — from a CSV
export, entirely on your machine. No bank login, no upload, no account.**

Subscription-finder apps want your bank credentials and a monthly fee of
their own (the irony). DrainCheck wants a CSV file. Export 6–12 months of
transactions from your bank or credit card, point DrainCheck at it, and get
back every recurring charge it can find: what it costs per year, when it
renews next, which ones raised their price, which started as a "free"
trial, and which categories you're paying for twice.

```
$ draincheck statement.csv

DrainCheck — recurring charges as of 2026-12-20
============================================================
10 active recurring charges: $458.67/month equivalent, $5,504.10/year
  subscriptions $1,621.02/yr · bills $3,883.08/yr

Merchant           Type            Cadence        Latest   Per year   Next expected  Conf.
-----------------  --------------  --------------  -------  ---------  -------------  -----
Hydro One          variable bill   monthly        $184.59  $2,215.08  2026-12-22     96%
Bell Mobility      recurring bill  monthly         $85.00   $1,020.00  2027-01-18     99%
Iron Paradise Gym  subscription    every 2 weeks   $24.99   $649.74    2027-01-01     99%
Intact Insurance   recurring bill  yearly         $648.00  $648.00    2027-08-14     83%
Adobe              subscription    monthly         $22.99   $275.88    2026-12-25     93%
Netflix            subscription    monthly         $17.99   $215.88    2027-01-12     98%
...

Worth a look:
  • Adobe: started as a $0.99 trial/intro, now $22.99
  • Netflix: price increased 16% on 2026-01-12 ($15.49 → $17.99)
  • 2 active streaming services (Hulu, Netflix) — worth checking for overlap
  • The Economist: no charge since 2026-06-05 — possibly cancelled or ended
```

(That's the bundled synthetic sample — try it yourself below.)

## Install

Requires Python 3.10+. No dependencies.

```sh
git clone https://github.com/slawlor/draincheck
cd draincheck
pip install .
```

Or run it without installing:

```sh
PYTHONPATH=src python3 -m draincheck examples/sample.csv
```

## Usage

1. Export transactions as CSV from your bank/card (6–12 months is ideal;
   yearly renewals need a year+ of history to spot).
2. Run it:

```sh
draincheck statement.csv
draincheck chequing.csv visa.csv        # multiple files, overlaps de-duplicated
draincheck statement.csv --html report.html --json report.json
```

Options: `--expenses auto|negative|positive` (sign convention, auto-detected
by default), `--dayfirst` for DD/MM/YYYY dates, `--as-of YYYY-MM-DD`,
`--min-confidence 0..1`.

## What it detects

- **Cadences** from weekly to yearly, including every-2-weeks gyms and
  once-a-year insurance, with a confidence score per series.
- **Two plans, one merchant** — a $2.99 cloud plan and a $16.99 TV plan
  billed by the same company are reported separately.
- **Price increases**, with the date and the old → new amounts.
- **Trial conversions** — a $0.99 intro that became $22.99/month.
- **Upcoming big renewals** (quarterly and up, within 45 days).
- **Possibly-ended charges** that stopped appearing.
- **Category overlap** — two streaming services, two music services, etc.
- **Bills vs subscriptions** — fixed subscriptions, recurring bills, and
  variable bills (utilities) are separated so the totals mean something.
- Groceries and coffee are *not* subscriptions, and DrainCheck knows it:
  irregular amounts at irregular intervals don't pass.

Messy exports are expected: semicolon delimiters, debit/credit columns,
preamble lines before the header, `DD/MM/YYYY` dates, `SQ *`/`PAYPAL *`
processor prefixes, store numbers — all handled.

## Privacy

Your statement never leaves your machine. DrainCheck has no network code,
no telemetry, and no dependencies to phone home. The HTML report is a
single self-contained file.

## Limitations

Detection is heuristic. Two different plans from one merchant at similar
prices can merge; a brand-new subscription needs a few charges before it
shows up; yearly charges need two occurrences. Verify before cancelling
anything. This is not financial advice.

## Development

```sh
PYTHONPATH=src python3 -m unittest discover -s tests
python3 examples/make_sample.py > examples/sample.csv   # regenerate sample
```

## License

MIT
