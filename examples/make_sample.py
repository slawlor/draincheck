#!/usr/bin/env python3
"""Generate the synthetic sample statement (no real person's data).

Run: python3 examples/make_sample.py > examples/sample.csv
"""

import csv
import random
import sys
from datetime import date, timedelta

random.seed(20261226)
rows: list[tuple[date, str, float]] = []


def monthly(start: date, months: int, desc: str, amount, day: int = 15):
    for i in range(months):
        month = start.month - 1 + i
        when = date(start.year + month // 12, month % 12 + 1, day)
        amt = amount(i, when) if callable(amount) else amount
        rows.append((when, desc, -amt))


def every(start: date, step_days: int, count: int, desc: str, amount):
    for i in range(count):
        when = start + timedelta(days=step_days * i)
        amt = amount(i, when) if callable(amount) else amount
        rows.append((when, desc, -amt))


start = date(2025, 7, 1)
# Streaming: price hike in Jan 2026, plus a second streaming service.
monthly(start, 18, "NETFLIX.COM", lambda i, w: 15.49 if w < date(2026, 1, 1) else 17.99, day=12)
monthly(date(2025, 9, 1), 16, "HULU", 7.99, day=20)
# Music, cloud + TV from the same merchant at different prices.
monthly(start, 18, "SPOTIFY", 11.99, day=3)
monthly(start, 18, "APPLE.COM/BILL", 2.99, day=8)
monthly(start, 18, "APPLE.COM/BILL", 16.99, day=8)
# Trial that converted.
monthly(date(2026, 3, 1), 10, "ADOBE", lambda i, w: 0.99 if i == 0 else 22.99, day=25)
# Gym every two weeks, phone bill, variable hydro, yearly insurance.
every(date(2025, 7, 4), 14, 39, "SQ *IRON PARADISE GYM", 24.99)
monthly(start, 18, "BELL MOBILITY", 85.00, day=18)
monthly(start, 18, "HYDRO ONE", lambda i, w: round(random.uniform(78, 196), 2), day=22)
rows.append((date(2025, 8, 14), "INTACT INSURANCE", -612.00))
rows.append((date(2026, 8, 14), "INTACT INSURANCE", -648.00))
# A magazine that quietly ended in mid-2026.
monthly(start, 12, "THE ECONOMIST", 24.99, day=5)
# Noise: groceries, coffee, payroll — should NOT be flagged as subscriptions.
for i in range(70):
    when = start + timedelta(days=random.randrange(0, 545))
    rows.append((when, random.choice(["LOBLAWS #1042", "METRO #88", "FARM BOY"]),
                 -round(random.uniform(18, 164), 2)))
for i in range(90):
    when = start + timedelta(days=random.randrange(0, 545))
    rows.append((when, "SQ *BLUE BOTTLE #4821", -round(random.uniform(4.5, 8.75), 2)))
every(date(2025, 7, 11), 14, 39, "PAYROLL DEPOSIT", -0)  # placeholder removed below
rows = [r for r in rows if r[1] != "PAYROLL DEPOSIT"]
for i in range(39):
    rows.append((date(2025, 7, 11) + timedelta(days=14 * i),
                 "PAYROLL DEPOSIT", 3240.00))

rows = [r for r in rows if r[0] <= date(2026, 12, 20)]
rows.sort()
writer = csv.writer(sys.stdout)
writer.writerow(["Date", "Description", "Amount"])
for when, desc, amt in rows:
    writer.writerow([when.isoformat(), desc, f"{amt:.2f}"])
