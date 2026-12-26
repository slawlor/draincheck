import unittest
from datetime import date, timedelta

from draincheck.detect import detect_series, summarize
from draincheck.parse import Transaction


def tx(when: date, merchant: str, cents: int) -> Transaction:
    return Transaction(date=when, description=merchant, merchant=merchant,
                       amount_cents=cents)


def monthly(merchant, cents, count=12, start=date(2026, 1, 15)):
    out = []
    for i in range(count):
        month = start.month - 1 + i
        out.append(tx(date(start.year + month // 12, month % 12 + 1, start.day),
                      merchant, cents(i) if callable(cents) else cents))
    return out


class TestDetect(unittest.TestCase):
    def test_monthly_subscription(self):
        series = detect_series(monthly("Netflix", 1799))
        self.assertEqual(len(series), 1)
        s = series[0]
        self.assertEqual(s.cadence.name, "monthly")
        self.assertEqual(s.annualized_cents, 1799 * 12)
        self.assertEqual(s.status, "active")
        self.assertEqual(s.next_expected, date(2027, 1, 15))

    def test_price_hike_flagged(self):
        txs = monthly("Netflix", lambda i: 1549 if i < 6 else 1799)
        (s,) = detect_series(txs)
        self.assertTrue(any("price increased" in f for f in s.flags))

    def test_same_merchant_two_plans_split(self):
        txs = monthly("Apple", 299) + monthly("Apple", 1699)
        series = detect_series(txs)
        self.assertEqual(sorted(s.latest_cents for s in series), [299, 1699])

    def test_yearly_with_two_charges(self):
        txs = [tx(date(2025, 8, 14), "Intact Insurance", 61200),
               tx(date(2026, 8, 14), "Intact Insurance", 64800)]
        (s,) = detect_series(txs, as_of=date(2026, 9, 1))
        self.assertEqual(s.cadence.name, "yearly")
        self.assertEqual(s.next_expected, date(2027, 8, 14))

    def test_biweekly_gym(self):
        txs = [tx(date(2026, 1, 2) + timedelta(days=14 * i), "Iron Paradise Gym", 2499)
               for i in range(20)]
        (s,) = detect_series(txs)
        self.assertEqual(s.cadence.name, "every 2 weeks")
        self.assertEqual(s.annualized_cents, 2499 * 26)

    def test_irregular_groceries_not_flagged(self):
        import random
        random.seed(7)
        txs = [tx(date(2026, 1, 1) + timedelta(days=random.randrange(330)),
                  "Loblaws", random.randrange(1800, 16400)) for _ in range(40)]
        self.assertEqual(detect_series(txs), [])

    def test_ended_series(self):
        txs = monthly("The Economist", 2499, count=6)
        (s,) = detect_series(txs, as_of=date(2026, 12, 1))
        self.assertEqual(s.status, "ended")

    def test_variable_utility_bill(self):
        amounts = [8200, 14100, 19600, 11000, 7800, 9200,
                   13400, 17800, 12100, 8600, 9900, 15200]
        txs = monthly("Hydro One", lambda i: amounts[i])
        (s,) = detect_series(txs)
        self.assertEqual(s.kind, "variable bill")
        self.assertFalse(any("price increased" in f for f in s.flags))

    def test_trial_conversion(self):
        txs = [tx(date(2026, 3, 25), "Adobe", 99)] + monthly(
            "Adobe", 2299, count=8, start=date(2026, 4, 25))
        (s,) = detect_series(txs)
        self.assertTrue(any("trial" in f for f in s.flags))

    def test_duplicate_category_flag(self):
        txs = monthly("Netflix", 1799) + monthly("Hulu", 799)
        series = detect_series(txs)
        summary = summarize(series, date(2026, 12, 20))
        self.assertTrue(any("streaming" in f for f in summary["duplicate_flags"]))
        self.assertEqual(summary["active_count"], 2)


if __name__ == "__main__":
    unittest.main()
