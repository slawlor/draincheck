# Changelog

## 0.2.0 — 2026-12-26

Hardening release: adversarial testing against nasty real-world exports,
plus the repeat-use features.

### Added
- OFX/QFX and QIF import alongside CSV (detected by content).
- `--state PATH`: remember a run locally and report what changed since
  last time — new subscriptions, price hikes, ended charges, net annual
  delta. `--no-update-state` to peek without overwriting.
- `--ics PATH`: iCalendar export of upcoming renewal dates.
- Cancellation hints for 34 common services in text/JSON/HTML reports.
- Tentative detection after two charges (monthly/quarterly), price
  decrease flags, paused/resumed flags, intro-pricing detection.
- French (Desjardins-style) headers, headerless TD-style CSV, RBC `CAD$`
  column, Monzo day-first dates, European amounts (`1.234,56`, `12,99`),
  trailing-minus amounts, pending-row skipping, full-refund netting.

### Fixed
- Sign-convention inference no longer lets card payments, payroll, or
  deposits outvote actual purchases in short exports.
- Interest charges, card payments, and internal transfers are no longer
  reported as subscriptions; rent paid by e-transfer still is.
- Multiple price hikes no longer reclassify a subscription as a variable
  bill; seasonal utilities annualize on their trailing average.
- Two same-merchant plans at similar prices, or the same price on
  different days, split into separate series; intro pricing no longer
  splits into a phantom ended series.
- Groceries/restaurants/fuel/pharmacy patterns that look regular are no
  longer flagged; a transit pass among per-ride charges is found again.
- Merchant normalization: accents preserved in matching, no false
  canonical matches (`NETFLIXX`, `CAMPBELL`), `Uber Eats`/`Google One`/
  `ChatGPT` recognized.
- Month-end billing predicts the next month-end instead of drifting.
- Helpful errors and documented exit codes (0 analyzed, 2 input error).

## 0.1.0 — 2026-12-26

Initial release: recurring-charge detection from CSV exports — cadences
weekly to yearly, price-hike and trial-conversion flags, category overlap,
terminal/JSON/HTML reports, zero dependencies.
