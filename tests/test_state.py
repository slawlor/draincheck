import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from draincheck.detect import CADENCES, Series
from draincheck.parse import Transaction
from draincheck.state import (
    STATE_VERSION,
    diff_snapshots,
    format_diff,
    load_state,
    save_state,
    series_key,
    snapshot,
)

CADENCE = {c.name: c for c in CADENCES}


def make_series(merchant, cents, cadence="monthly", status="active",
                last=date(2026, 11, 15), charges=4, category="other",
                kind="subscription"):
    cad = CADENCE[cadence]
    step = timedelta(days=round(cad.days))
    txs = [
        Transaction(
            date=last - step * (charges - 1 - i),
            description=merchant,
            merchant=merchant,
            amount_cents=cents,
        )
        for i in range(charges)
    ]
    return Series(
        merchant=merchant,
        category=category,
        kind=kind,
        cadence=cad,
        transactions=txs,
        confidence=0.9,
        next_expected=last + step,
        status=status,
    )


def old_snapshot(series, as_of=date(2026, 11, 1)):
    return snapshot(series, as_of)


class TestSeriesKey(unittest.TestCase):
    def test_price_hike_keeps_key(self):
        self.assertEqual(
            series_key("Netflix", "monthly", 1549),
            series_key("Netflix", "monthly", 1799),
        )

    def test_same_merchant_plans_differ(self):
        self.assertNotEqual(
            series_key("Apple", "monthly", 299),
            series_key("Apple", "monthly", 1699),
        )
        self.assertNotEqual(
            series_key("Apple", "monthly", 999),
            series_key("Apple", "monthly", 1299),
        )

    def test_normalization_and_cadence(self):
        self.assertEqual(
            series_key("  NETFLIX ", "Monthly", 1799),
            series_key("Netflix", "monthly", 1799),
        )
        self.assertNotEqual(
            series_key("Netflix", "monthly", 1799),
            series_key("Netflix", "yearly", 1799),
        )


class TestSnapshotPersistence(unittest.TestCase):
    def test_snapshot_structure_and_json(self):
        snap = snapshot([make_series("Netflix", 1799)], date(2026, 11, 1))
        self.assertEqual(snap["version"], STATE_VERSION)
        self.assertEqual(snap["as_of"], "2026-11-01")
        (entry,) = snap["series"]
        self.assertEqual(entry["merchant"], "Netflix")
        self.assertEqual(entry["cadence"], "monthly")
        self.assertEqual(entry["status"], "active")
        self.assertEqual(entry["latest_cents"], 1799)
        self.assertEqual(entry["annualized_cents"], 1799 * 12)
        self.assertEqual(entry["last_date"], "2026-11-15")
        self.assertEqual(entry["charges"], 4)
        json.dumps(snap)  # must be JSON-serializable

    def test_save_load_round_trip(self):
        series = [make_series("Netflix", 1799), make_series("Apple", 299)]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "state.json"
            save_state(path, series, date(2026, 11, 1))
            loaded = load_state(path)
            self.assertEqual(loaded, snapshot(series, date(2026, 11, 1)))
            # Saving again overwrites cleanly.
            save_state(path, series[:1], date(2026, 12, 1))
            loaded = load_state(path)
            self.assertEqual(loaded["as_of"], "2026-12-01")
            self.assertEqual(len(loaded["series"]), 1)

    def test_load_missing_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(load_state(Path(tmp) / "nope.json"))

    def test_load_corrupt_raises_value_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text("{not json", encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                load_state(path)
            self.assertIn("corrupt", str(ctx.exception))

    def test_load_wrong_version_raises_value_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text(
                json.dumps({"version": 999, "as_of": "2026-11-01",
                            "series": []}),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError) as ctx:
                load_state(path)
            self.assertIn("version", str(ctx.exception))


class TestDiff(unittest.TestCase):
    def test_new_subscription_detected(self):
        old = old_snapshot([make_series("Netflix", 1799)])
        new = [make_series("Netflix", 1799, last=date(2026, 12, 15)),
               make_series("Hulu", 799, last=date(2026, 12, 10))]
        diff = diff_snapshots(old, new, date(2026, 12, 20))
        self.assertEqual(diff["previous_as_of"], "2026-11-01")
        self.assertEqual([e["merchant"] for e in diff["new"]], ["Hulu"])
        self.assertEqual(diff["new"][0]["latest_cents"], 799)
        self.assertEqual(diff["ended"], [])
        self.assertEqual(diff["unchanged_count"], 1)
        self.assertEqual(diff["annual_delta_cents"], 799 * 12)
        json.dumps(diff)

    def test_ended_absent_detected(self):
        old = old_snapshot([make_series("Netflix", 1799),
                            make_series("Iron Paradise Gym", 2499,
                                        cadence="every 2 weeks")])
        diff = diff_snapshots(
            old, [make_series("Netflix", 1799, last=date(2026, 12, 15))],
            date(2026, 12, 20),
        )
        self.assertEqual([e["merchant"] for e in diff["ended"]],
                         ["Iron Paradise Gym"])
        self.assertEqual(diff["new"], [])
        self.assertEqual(diff["annual_delta_cents"], -2499 * 26)

    def test_ended_status_transition_detected(self):
        old = old_snapshot([make_series("The Economist", 2499)])
        new = [make_series("The Economist", 2499, status="ended",
                           last=date(2026, 8, 15))]
        diff = diff_snapshots(old, new, date(2026, 12, 20))
        self.assertEqual([e["merchant"] for e in diff["ended"]],
                         ["The Economist"])
        self.assertEqual(diff["new"], [])
        self.assertEqual(diff["annual_delta_cents"], -2499 * 12)

    def test_already_ended_old_series_not_rereported(self):
        old = old_snapshot([make_series("Old Thing", 999, status="ended")])
        diff = diff_snapshots(old, [], date(2026, 12, 20))
        self.assertEqual(diff["ended"], [])
        self.assertEqual(diff["annual_delta_cents"], 0)

    def test_price_hike_matched_despite_amount_change(self):
        # 1249 -> 1549 crosses a series_key bucket boundary, so this also
        # proves diff matching does not rely on key equality.
        self.assertNotEqual(series_key("Netflix", "monthly", 1249),
                            series_key("Netflix", "monthly", 1549))
        old = old_snapshot([make_series("Netflix", 1249)])
        new = [make_series("Netflix", 1549, last=date(2026, 12, 15))]
        diff = diff_snapshots(old, new, date(2026, 12, 20))
        self.assertEqual(diff["new"], [])
        self.assertEqual(diff["ended"], [])
        (change,) = diff["price_changes"]
        self.assertEqual(change["merchant"], "Netflix")
        self.assertEqual(change["old_cents"], 1249)
        self.assertEqual(change["new_cents"], 1549)
        self.assertEqual(change["cadence"], "monthly")
        self.assertEqual(diff["annual_delta_cents"], 300 * 12)
        self.assertEqual(diff["unchanged_count"], 0)

    def test_two_same_merchant_plans_not_cross_matched(self):
        old = old_snapshot([make_series("Apple", 299),
                            make_series("Apple", 1699)])
        # Order reversed, cheap plan hikes: must pair 299->349, 1699->1699.
        new = [make_series("Apple", 1699, last=date(2026, 12, 15)),
               make_series("Apple", 349, last=date(2026, 12, 15))]
        diff = diff_snapshots(old, new, date(2026, 12, 20))
        self.assertEqual(diff["new"], [])
        self.assertEqual(diff["ended"], [])
        (change,) = diff["price_changes"]
        self.assertEqual((change["old_cents"], change["new_cents"]),
                         (299, 349))
        self.assertEqual(diff["unchanged_count"], 1)

    def test_close_plans_unchanged_not_swapped(self):
        old = old_snapshot([make_series("Apple", 999),
                            make_series("Apple", 1299)])
        new = [make_series("Apple", 1299, last=date(2026, 12, 15)),
               make_series("Apple", 999, last=date(2026, 12, 15))]
        diff = diff_snapshots(old, new, date(2026, 12, 20))
        self.assertEqual(diff["price_changes"], [])
        self.assertEqual(diff["new"], [])
        self.assertEqual(diff["ended"], [])
        self.assertEqual(diff["unchanged_count"], 2)

    def test_one_plan_ends_sibling_hikes(self):
        old = old_snapshot([make_series("Apple", 299),
                            make_series("Apple", 1699)])
        new = [make_series("Apple", 1799, last=date(2026, 12, 15))]
        diff = diff_snapshots(old, new, date(2026, 12, 20))
        # 1799 pairs with the 1699 plan (price change); 299 plan ended.
        (change,) = diff["price_changes"]
        self.assertEqual((change["old_cents"], change["new_cents"]),
                         (1699, 1799))
        self.assertEqual([e["latest_cents"] for e in diff["ended"]], [299])
        self.assertEqual(diff["new"], [])

    def test_far_apart_amounts_not_matched(self):
        old = old_snapshot([make_series("Apple", 299)])
        new = [make_series("Apple", 1699, last=date(2026, 12, 15))]
        diff = diff_snapshots(old, new, date(2026, 12, 20))
        self.assertEqual(diff["price_changes"], [])
        self.assertEqual([e["latest_cents"] for e in diff["new"]], [1699])
        self.assertEqual([e["latest_cents"] for e in diff["ended"]], [299])

    def test_small_price_move_below_threshold(self):
        old = old_snapshot([make_series("Netflix", 1799)])
        new = [make_series("Netflix", 1829, last=date(2026, 12, 15))]
        diff = diff_snapshots(old, new, date(2026, 12, 20))
        self.assertEqual(diff["price_changes"], [])
        self.assertEqual(diff["unchanged_count"], 1)

    def test_unchanged_everything(self):
        series = [make_series("Netflix", 1799), make_series("Spotify", 1199)]
        diff = diff_snapshots(old_snapshot(series), series, date(2026, 11, 20))
        self.assertEqual(diff["new"], [])
        self.assertEqual(diff["ended"], [])
        self.assertEqual(diff["price_changes"], [])
        self.assertEqual(diff["renewed"], [])
        self.assertEqual(diff["unchanged_count"], 2)
        self.assertEqual(diff["annual_delta_cents"], 0)

    def test_renewed_when_charged_again(self):
        old = old_snapshot([make_series("Intact Insurance", 61200,
                                        cadence="yearly",
                                        last=date(2025, 8, 14))])
        new = [make_series("Intact Insurance", 61200, cadence="yearly",
                           last=date(2026, 8, 14))]
        diff = diff_snapshots(old, new, date(2026, 9, 1))
        self.assertEqual([e["merchant"] for e in diff["renewed"]],
                         ["Intact Insurance"])
        self.assertEqual(diff["unchanged_count"], 1)

    def test_resumed_series_reported_as_new(self):
        old = old_snapshot([make_series("Hulu", 799, status="ended",
                                        last=date(2026, 5, 15))])
        new = [make_series("Hulu", 799, last=date(2026, 12, 15))]
        diff = diff_snapshots(old, new, date(2026, 12, 20))
        (entry,) = diff["new"]
        self.assertEqual(entry["merchant"], "Hulu")
        self.assertTrue(entry["resumed"])
        self.assertEqual(diff["annual_delta_cents"], 799 * 12)

    def test_new_already_ended_included_but_not_in_delta(self):
        old = old_snapshot([make_series("Netflix", 1799)])
        new = [make_series("Netflix", 1799, last=date(2026, 12, 15)),
               make_series("Forgotten Trial", 1299, status="ended",
                           last=date(2026, 9, 15))]
        diff = diff_snapshots(old, new, date(2026, 12, 20))
        (entry,) = diff["new"]
        self.assertEqual(entry["merchant"], "Forgotten Trial")
        self.assertEqual(entry["status"], "ended")
        self.assertEqual(diff["annual_delta_cents"], 0)

    def test_diff_without_previous_snapshot_raises(self):
        with self.assertRaises(ValueError):
            diff_snapshots(None, [], date(2026, 12, 20))


class TestFormatDiff(unittest.TestCase):
    def test_format_contains_key_facts(self):
        old = old_snapshot([make_series("Netflix", 1549),
                            make_series("Iron Paradise Gym", 2499,
                                        cadence="every 2 weeks")])
        new = [make_series("Netflix", 1799, last=date(2026, 12, 15)),
               make_series("Hulu", 799, last=date(2026, 12, 10))]
        text = format_diff(diff_snapshots(old, new, date(2026, 12, 20)))
        self.assertIn("Since your last check (2026-11-01):", text)
        self.assertIn("New: Hulu", text)
        self.assertIn("$7.99", text)
        self.assertIn("Ended: Iron Paradise Gym", text)
        self.assertIn("Price change: Netflix", text)
        self.assertIn("$15.49", text)
        self.assertIn("$17.99", text)
        self.assertIn("Net annual change:", text)
        self.assertIn("/year", text)

    def test_format_no_changes(self):
        series = [make_series("Netflix", 1799)]
        text = format_diff(
            diff_snapshots(old_snapshot(series), series, date(2026, 11, 20))
        )
        self.assertIn("Since your last check (2026-11-01):", text)
        self.assertIn("No changes", text)

    def test_format_empty_input(self):
        self.assertEqual(format_diff(None), "")
        self.assertEqual(format_diff({}), "")


if __name__ == "__main__":
    unittest.main()
