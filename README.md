# DrainCheck

**Find the subscriptions quietly draining your bank account — from a bank
export, entirely on your machine. No bank login, no upload, no account.**

Subscription-finder apps want your bank credentials and a monthly fee of
their own (the irony). DrainCheck wants a file. Export 6–12 months of
transactions from your bank or credit card (CSV, OFX, or QIF), point
DrainCheck at it, and get back every recurring charge it can find: what it
costs per year, when it renews next, which ones raised their price, which
started as a "free" trial, and which categories you're paying for twice.

```
$ draincheck statement.csv

DrainCheck — recurring charges as of 2026-12-20
============================================================
10 active recurring charges: $432.54/month equivalent, $5,190.50/year
  subscriptions $1,621.02/yr · bills $3,569.48/yr

Merchant           Type            Cadence        Latest   Per year   Next expected  Conf.
-----------------  --------------  --------------  -------  ---------  -------------  -----
Hydro One          variable bill   monthly        $184.59  $1,901.48  2026-12-22     96%
Bell               recurring bill  monthly        $85.00   $1,020.00  2027-01-18     99%
Iron Paradise Gym  subscription    every 2 weeks   $24.99   $649.74    2027-01-01     99%
Intact Insurance   recurring bill  yearly         $648.00  $648.00    2027-08-14     83%
Adobe              subscription    monthly        $22.99   $275.88    2026-12-25     87%
Netflix            subscription    monthly        $17.99   $215.88    2027-01-12     98%
...

Worth a look:
  • Adobe: started as a $0.99 trial/intro, now $22.99
  • Netflix: price increased 16% on 2026-01-12 ($15.49 → $17.99)
  • 2 active streaming services (Hulu, Netflix) — worth checking for overlap
  • The Economist: no charge since 2026-06-05 — possibly cancelled or ended

If you want out:
  • Netflix: Cancel at netflix.com/account (Account → Cancel Membership).
  • Adobe: Cancel at adobe.com (sign in → Account → Plans → Manage plan → Cancel).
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

1. Export transactions from your bank/card (6–12 months is ideal; yearly
   renewals need a year+ of history to spot). See
   [exporting from your bank](#exporting-from-your-bank) below.
2. Run it:

```sh
draincheck statement.csv
draincheck chequing.csv visa.ofx        # multiple files, overlaps de-duplicated
draincheck statement.csv --html report.html --json report.json
draincheck statement.csv --ics renewals.ics   # renewal dates for your calendar
```

### What changed since last time?

Run monthly with a state file and DrainCheck remembers the previous run
(locally, in a JSON file you choose) and reports the diff — new
subscriptions, price hikes, charges that ended:

```sh
draincheck statement.csv --state ~/.draincheck-state.json
```

```
Since your last check (2026-11-20):
  • New: ChatGPT — $20.00 monthly ($240.00/year)
  • Ended: Hulu — $7.99 monthly (was $95.88/year)
  • Price change: Netflix — $17.99 → $19.99 monthly (+$24.00/year)
  • 8 unchanged
  Net annual change: +$168.12/year
```

Options: `--expenses auto|negative|positive` (CSV sign convention,
auto-detected by default), `--dayfirst` for DD/MM/YYYY dates,
`--as-of YYYY-MM-DD`, `--min-confidence 0..1`, `--no-update-state`.
Exit codes: `0` = analyzed (even if nothing recurring was found),
`2` = input/usage error.

## What it detects

- **Cadences** from weekly to yearly, including every-2-weeks gyms and
  once-a-year insurance, with a confidence score per series. A brand-new
  subscription shows up after two charges, marked tentative.
- **Two plans, one merchant** — a $2.99 cloud plan and a $16.99 TV plan
  billed by the same company are reported separately, even at similar
  prices ($9.99 + $12.99) or the same price on different days (two
  people's Netflix).
- **Price increases and decreases**, with dates and old → new amounts,
  including multiple hikes over the years.
- **Trial and intro-pricing conversions** — a $0.99 intro, or three
  half-price months, that became full price.
- **Upcoming big renewals** (quarterly and up, within 45 days), plus an
  `.ics` calendar export of every expected renewal.
- **Possibly-ended and paused/resumed charges.**
- **Category overlap** — two streaming services, two music services, etc.
- **Cancellation hints** for common services, right in the report.
- **Bills vs subscriptions** — fixed subscriptions, recurring bills, and
  variable bills (utilities, annualized on their trailing average so a
  January heating bill doesn't skew the year) are separated so the totals
  mean something.
- Groceries, restaurants, fuel, and pharmacies are *not* subscriptions,
  and DrainCheck knows it. Neither are card payments, payroll, internal
  transfers, interest charges, or refunded charges (full refunds net out).

Messy exports are expected: CSV/OFX/QIF, semicolon delimiters,
debit/credit columns, headerless files, preamble lines, French headers
(Desjardins-style `Retrait`/`Dépôt`, decimal commas), `DD/MM/YYYY` dates,
European amounts (`1.234,56`), `SQ *`/`PAYPAL *` processor prefixes,
pending rows, store numbers — all handled.

## Exporting from your bank

Generic paths; menus move around, but the idea is always *account →
transactions → download/export → choose a date range (6–12 months) →
CSV or OFX*. Prefer the widest date range the bank allows.

- **TD (Canada):** EasyWeb → account → *Download* (top of transaction
  list) → CSV. TD's CSV has no header row; DrainCheck handles that.
- **RBC:** Online Banking → account → *Download Transactions* → CSV or
  OFX/Quicken.
- **Tangerine:** account → *Download transactions* → CSV.
- **CIBC:** account → *Download* → CSV.
- **Desjardins:** AccèsD → account → *Télécharger* / export → CSV.
  French headers and decimal commas are fine.
- **Scotiabank / BMO:** account → transaction history → download → CSV.
- **Chase / Bank of America / Wells Fargo / Citi:** account activity →
  *Download* → CSV or QFX (OFX). Choose a custom date range.
- **Amex:** Statements & Activity → *Download* → CSV.
- **Monzo / Starling / Revolut:** app → account → statements/export → CSV.

If your bank only offers PDF statements, DrainCheck can't read those —
look for a "download transactions" option separate from statements.

## Privacy

Your statement never leaves your machine. DrainCheck has no network code,
no telemetry, and no dependencies to phone home. The HTML report is a
single self-contained file; the state file is plain JSON you control.

## FAQ

**It missed a subscription.** It may need more history (two charges
minimum, three to be confident; yearly charges need two occurrences, so
export 13+ months), or the merchant name may vary between charges. Try
`--min-confidence 0.4` to see weaker candidates.

**It flagged something that isn't a subscription.** Rent, mortgage, and
utilities are reported as bills on purpose — they're recurring money out.
Everyday spending is filtered, but a perfectly regular weekly purchase can
still slip through; the confidence score is your guide.

**Two plans merged into one.** Same merchant, same price, same day is
genuinely ambiguous; DrainCheck splits what it can (different prices,
different days, duplicate dates) and documents the rest as a limitation.

**Is my data uploaded anywhere?** No. There is no network code in the
package at all — grep it.

## Limitations

Detection is heuristic. A subscription paid annually with one charge in
the window is invisible; cash-paid subscriptions don't exist as far as any
statement tool is concerned. Verify before cancelling anything. This is
not financial advice.

## Development

```sh
PYTHONPATH=src python3 -m unittest discover -s tests
python3 examples/make_sample.py > examples/sample.csv   # regenerate sample
```

## License

MIT
