import unittest
from datetime import date

from draincheck.calendar import to_ics
from draincheck.detect import CADENCES, Series
from draincheck.parse import Transaction

AS_OF = date(2026, 12, 26)


def make_series(merchant="Netflix", cadence="monthly", cents=1799,
                next_expected=date(2027, 1, 15), status="active",
                kind="subscription", category="streaming", flags=None):
    cadence_obj = next(c for c in CADENCES if c.name == cadence)
    tx = Transaction(date=date(2026, 12, 15), description=merchant,
                     merchant=merchant, amount_cents=cents)
    return Series(merchant=merchant, category=category, kind=kind,
                  cadence=cadence_obj, transactions=[tx], confidence=0.9,
                  next_expected=next_expected, status=status,
                  flags=flags or [])


def unfolded(ics):
    return ics.replace("\r\n ", "")


def event_dates(ics):
    return [line.split(":", 1)[1] for line in unfolded(ics).split("\r\n")
            if line.startswith("DTSTART")]


class TestCalendar(unittest.TestCase):
    def test_structure_and_crlf(self):
        ics = to_ics([make_series()], AS_OF, horizon_days=30)
        self.assertTrue(ics.startswith("BEGIN:VCALENDAR\r\n"))
        self.assertIn("VERSION:2.0\r\n", ics)
        self.assertIn("PRODID:-//DrainCheck//EN\r\n", ics)
        self.assertIn("CALSCALE:GREGORIAN\r\n", ics)
        self.assertTrue(ics.endswith("END:VCALENDAR\r\n"))
        # No bare LF or CR anywhere: every newline is part of a CRLF.
        stripped = ics.replace("\r\n", "")
        self.assertNotIn("\n", stripped)
        self.assertNotIn("\r", stripped)

    def test_event_fields_and_deterministic_dtstamp(self):
        ics = unfolded(to_ics([make_series()], AS_OF, horizon_days=30))
        self.assertIn("DTSTAMP:20261226T000000Z", ics)
        self.assertIn("DTSTART;VALUE=DATE:20270115", ics)
        self.assertIn("DTEND;VALUE=DATE:20270116", ics)  # exclusive end
        self.assertIn("SUMMARY:Netflix renewal (~$17.99)", ics)
        self.assertIn("monthly subscription", ics)
        self.assertIn("Annualized: ~$215.88/year", ics)

    def test_ended_skipped_overdue_included(self):
        ended = make_series(merchant="Hulu", status="ended")
        overdue = make_series(merchant="Spotify", status="overdue",
                              next_expected=date(2026, 12, 20))
        ics = unfolded(to_ics([ended, overdue], AS_OF, horizon_days=30))
        self.assertNotIn("Hulu", ics)
        self.assertIn("Spotify renewal", ics)
        # The overdue (already past) expected date is still exported.
        self.assertIn("DTSTART;VALUE=DATE:20261220", ics)
        self.assertIn("overdue", ics)

    def test_monthly_expansion_count_within_horizon(self):
        # 2027-01-15 monthly through 2026-12-26 + 370d = 2027-12-31:
        # Jan..Dec 2027 is 12 occurrences; 2028-01-15 is beyond.
        ics = to_ics([make_series()], AS_OF)  # default horizon 370
        self.assertEqual(event_dates(ics),
                         [f"2027{m:02d}15" for m in range(1, 13)])

    def test_quarterly_and_yearly_expansion(self):
        quarterly = make_series(cadence="quarterly",
                                next_expected=date(2027, 2, 1))
        self.assertEqual(
            event_dates(to_ics([quarterly], AS_OF, horizon_days=370)),
            ["20270201", "20270501", "20270801", "20271101"])
        yearly = make_series(cadence="yearly",
                             next_expected=date(2027, 8, 14))
        self.assertEqual(
            event_dates(to_ics([yearly], AS_OF, horizon_days=370)),
            ["20270814"])

    def test_weekly_expansion_and_per_series_cap(self):
        weekly = make_series(cadence="weekly",
                             next_expected=date(2027, 1, 4))
        dates = event_dates(to_ics([weekly], AS_OF, horizon_days=40))
        self.assertEqual(dates, ["20270104", "20270111", "20270118",
                                 "20270125", "20270201"])
        capped = event_dates(to_ics([weekly], AS_OF, horizon_days=10000))
        self.assertEqual(len(capped), 60)

    def test_month_end_anchor_does_not_drift(self):
        series = make_series(next_expected=date(2027, 1, 31))
        self.assertEqual(
            event_dates(to_ics([series], AS_OF, horizon_days=100)),
            ["20270131", "20270228", "20270331"])

    def test_escaping(self):
        series = make_series(merchant="Acme, Inc.; Subs\\Co\nLine2")
        ics = unfolded(to_ics([series], AS_OF, horizon_days=30))
        self.assertIn(r"SUMMARY:Acme\, Inc.\; Subs\\Co\nLine2 renewal",
                      ics)

    def test_line_folding_at_75_octets(self):
        # Long multi-byte merchant forces folding; no physical line may
        # exceed 75 octets and unfolding must restore the summary.
        merchant = "Café Über Streaming " * 6
        series = make_series(merchant=merchant.strip())
        ics = to_ics([series], AS_OF, horizon_days=30)
        physical = ics.split("\r\n")
        for line in physical:
            self.assertLessEqual(len(line.encode("utf-8")), 75)
        self.assertTrue(any(line.startswith(" ") for line in physical))
        self.assertIn(f"SUMMARY:{merchant.strip()} renewal",
                      unfolded(ics))

    def test_uid_unique_and_stable(self):
        cheap = make_series(merchant="Apple", cents=299)
        pricey = make_series(merchant="Apple", cents=1699)
        first = to_ics([cheap, pricey], AS_OF, horizon_days=60)
        second = to_ics([cheap, pricey], AS_OF, horizon_days=60)
        self.assertEqual(first, second)  # fully deterministic
        uids = [line[4:] for line in unfolded(first).split("\r\n")
                if line.startswith("UID:")]
        self.assertEqual(len(uids), len(set(uids)))
        self.assertTrue(all(uid.startswith("apple-2027") for uid in uids))

    def test_events_sorted_by_date(self):
        later = make_series(merchant="Later", next_expected=date(2027, 3, 1))
        sooner = make_series(merchant="Sooner",
                             next_expected=date(2027, 1, 10))
        dates = event_dates(to_ics([later, sooner], AS_OF,
                                   horizon_days=90))
        self.assertEqual(dates, sorted(dates))
        self.assertEqual(dates[0], "20270110")

    def test_empty_and_beyond_horizon(self):
        empty = to_ics([], AS_OF)
        self.assertNotIn("VEVENT", empty)
        self.assertTrue(empty.startswith("BEGIN:VCALENDAR\r\n"))
        far = make_series(next_expected=date(2029, 1, 15))
        self.assertNotIn("VEVENT", to_ics([far], AS_OF, horizon_days=370))


if __name__ == "__main__":
    unittest.main()
