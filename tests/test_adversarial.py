"""Adversarial fixtures: nasty real-world exports and detection traps.

Every test here corresponds to a case that broke (or could break) an
earlier version. Synthetic data only.
"""

import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from draincheck.detect import detect_series
from draincheck.parse import Transaction, normalize_merchant, parse_amount, parse_files


def write(text, suffix=".csv", encoding="utf-8"):
    tmp = tempfile.NamedTemporaryFile(
        "w", suffix=suffix, delete=False, encoding=encoding, newline=""
    )
    tmp.write(text)
    tmp.close()
    return Path(tmp.name)


def tx(when, merchant, cents):
    return Transaction(date=when, description=merchant, merchant=merchant,
                       amount_cents=cents)


def monthly(merchant, cents, count=12, start=date(2026, 1, 15)):
    out = []
    for i in range(count):
        month = start.month - 1 + i
        out.append(tx(date(start.year + month // 12, month % 12 + 1, start.day),
                      merchant, cents(i) if callable(cents) else cents))
    return out


class TestAmountFormats(unittest.TestCase):
    def test_european_formats(self):
        self.assertEqual(parse_amount("1.234,56"), 123456)
        self.assertEqual(parse_amount("12,99"), 1299)
        self.assertEqual(parse_amount("1 234,56"), 123456)
        self.assertEqual(parse_amount("€12,99"), 1299)

    def test_trailing_minus_and_codes(self):
        self.assertEqual(parse_amount("12.99-"), -1299)
        self.assertEqual(parse_amount("$12.99 CAD"), 1299)
        self.assertEqual(parse_amount("1,234"), 123400)


class TestBankFormats(unittest.TestCase):
    def test_desjardins_french(self):
        path = write("Date;Description;Retrait;Dépôt\n"
                     "2026-01-05;NETFLIX;15,49;\n2026-02-05;NETFLIX;15,49;\n")
        result = parse_files([path])
        self.assertEqual(len(result.transactions), 2)
        self.assertEqual(result.transactions[0].amount_cents, 1549)

    def test_french_montant_decimal_comma(self):
        path = write("Date;Description;Montant\n2026-01-05;NETFLIX;-15,49\n")
        self.assertEqual(parse_files([path]).transactions[0].amount_cents, 1549)

    def test_rbc_cad_column(self):
        path = write("Account Type,Account Number,Transaction Date,"
                     "Cheque Number,Description 1,Description 2,CAD$,USD$\n"
                     "Chequing,123,1/5/2026,,NETFLIX,,-15.49,\n")
        result = parse_files([path])
        self.assertEqual(len(result.transactions), 1)
        self.assertEqual(result.transactions[0].merchant, "Netflix")

    def test_headerless_td_style(self):
        path = write("01/05/2026,NETFLIX,15.49,,1000.00\n"
                     "02/05/2026,NETFLIX,15.49,,984.51\n")
        result = parse_files([path])
        self.assertEqual(len(result.transactions), 2)

    def test_monzo_dayfirst(self):
        path = write(
            "Transaction ID,Date,Time,Type,Name,Emoji,Category,Amount,"
            "Currency,Local amount,Local currency,Notes and #tags,Address,"
            "Receipt,Description,Category split\n"
            "tx1,05/01/2026,10:00,Card payment,Netflix,,Entertainment,"
            "-15.49,GBP,-15.49,GBP,,,,Netflix,\n")
        result = parse_files([path])
        self.assertEqual(result.transactions[0].date, date(2026, 1, 5))

    def test_quoted_newline_and_comma(self):
        path = write('Date,Description,Amount\n'
                     '2026-01-05,"NETFLIX\nCOM",-15.49\n'
                     '2026-02-05,"NETFLIX, INC",-15.49\n')
        self.assertEqual(len(parse_files([path]).transactions), 2)

    def test_bom_crlf_latin1(self):
        path = write("\ufeffDate,Description,Amount\r\n"
                     "2026-01-05,NETFLIX,-15.49\r\n")
        self.assertEqual(len(parse_files([path]).transactions), 1)
        path = write("Date,Description,Amount\n2026-01-05,CAFÉ DÉPÔT,-15.49\n",
                     encoding="latin-1")
        self.assertEqual(parse_files([path]).transactions[0].merchant,
                         "Cafe Depot")

    def test_pending_rows_skipped(self):
        path = write("Date,Description,Amount,Status\n"
                     "2026-01-05,NETFLIX,-15.49,Pending\n"
                     "2026-02-05,NETFLIX,-15.49,Posted\n")
        result = parse_files([path])
        self.assertEqual(len(result.transactions), 1)
        self.assertEqual(result.pending_skipped, 1)

    def test_empty_and_garbage_raise_helpfully(self):
        with self.assertRaises(ValueError):
            parse_files([write("")])
        with self.assertRaises(ValueError):
            parse_files([write("hello world\nfoo bar\n")])
        with self.assertRaises(ValueError):
            parse_files(["/nonexistent/statement.csv"])


class TestSignInference(unittest.TestCase):
    def test_card_payments_do_not_outvote_charges(self):
        rows = "".join(
            f"2026-0{m}-05,NETFLIX,15.49\n2026-0{m}-20,"
            f"PAYMENT RECEIVED - THANK YOU,-500\n" for m in (1, 2, 3))
        result = parse_files([write("Date,Description,Amount\n" + rows)])
        self.assertEqual(len(result.transactions), 3)
        self.assertTrue(all(t.merchant == "Netflix"
                            for t in result.transactions))

    def test_deposits_do_not_outvote_expenses(self):
        path = write("Date,Description,Amount\n"
                     "2026-01-05,NETFLIX,-15.49\n2026-02-05,NETFLIX,-15.49\n"
                     "2026-03-05,NETFLIX,-15.49\n"
                     "2026-01-01,DEPOSIT A,100\n2026-01-02,DEPOSIT B,100\n"
                     "2026-01-03,DEPOSIT C,100\n2026-01-04,DEPOSIT D,100\n")
        result = parse_files([path])
        self.assertEqual(len(result.transactions), 3)


class TestNonExpenses(unittest.TestCase):
    def parse(self, rows):
        return parse_files([write("Date,Description,Amount\n" + rows)])

    def test_interest_and_transfers_excluded(self):
        result = self.parse(
            "2026-01-05,INTEREST CHARGE,23.41\n"
            "2026-02-05,INTEREST CHARGE,19.02\n"
            "2026-01-01,TRANSFER TO SAVINGS,-500\n"
            "2026-02-01,TRANSFER TO SAVINGS,-500\n"
            "2026-01-10,TD VISA PAYMENT,-800\n")
        self.assertEqual(result.transactions, [])

    def test_rent_etransfer_kept(self):
        result = self.parse(
            "2026-01-01,INTERAC E-TRANSFER TO LANDLORD,-1850\n"
            "2026-02-01,INTERAC E-TRANSFER TO LANDLORD,-1850\n")
        self.assertEqual(len(result.transactions), 2)

    def test_full_refund_nets_latest_charge(self):
        result = self.parse(
            "2026-01-05,NETFLIX,-15.49\n2026-02-05,NETFLIX,-15.49\n"
            "2026-03-05,NETFLIX,-15.49\n2026-03-06,NETFLIX REFUND,15.49\n")
        self.assertEqual([t.date.month for t in result.transactions], [1, 2])
        self.assertEqual(result.refunds_netted, 1)


class TestNormalize(unittest.TestCase):
    def test_no_false_canonical(self):
        self.assertNotEqual(normalize_merchant("NETFLIXX"), "Netflix")
        self.assertEqual(normalize_merchant("CAMPBELL SOUP"), "Campbell Soup")

    def test_specific_services(self):
        self.assertEqual(normalize_merchant("GOOGLE *GOOGLE ONE"), "Google One")
        self.assertEqual(normalize_merchant("UBER *EATS"), "Uber Eats")
        self.assertEqual(normalize_merchant("OPENAI *CHATGPT"), "ChatGPT")
        self.assertEqual(normalize_merchant("SQ *SQ *COFFEE"), "Coffee")
        self.assertEqual(normalize_merchant("HYDRO-QUEBEC"), "Hydro-Québec")


class TestDetectionTraps(unittest.TestCase):
    def test_everyday_spending_not_subscriptions(self):
        groceries = [tx(date(2026, 1, 3) + timedelta(days=7 * i), "Loblaws",
                        12000 + [0, 800, -600, 1200, -900, 400][i % 6])
                     for i in range(12)]
        gas = [tx(date(2026, 1, 2) + timedelta(days=7 * i), "Shell", 6000)
               for i in range(12)]
        pharmacy = monthly("Pharmaprix", lambda i: 3400 + (i % 3) * 120)
        self.assertEqual(detect_series(groceries + gas + pharmacy), [])

    def test_multiple_price_hikes_one_series(self):
        txs = monthly("Netflix", lambda i: [999, 1199, 1399, 1549][min(i // 3, 3)])
        (s,) = detect_series(txs)
        self.assertEqual(s.kind, "subscription")
        self.assertEqual(len(s.price_changes()), 3)

    def test_price_decrease_flagged(self):
        txs = monthly("Netflix", lambda i: 1999 if i < 6 else 1499)
        (s,) = detect_series(txs)
        self.assertTrue(any("decreased" in f for f in s.flags))

    def test_two_people_same_price_offset_days(self):
        txs = (monthly("Netflix", 1549, start=date(2026, 1, 5))
               + monthly("Netflix", 1549, start=date(2026, 1, 20)))
        series = detect_series(txs)
        self.assertEqual(len(series), 2)
        self.assertTrue(all(s.cadence.name == "monthly" for s in series))

    def test_similar_price_plans_split(self):
        txs = (monthly("Apple", 999, start=date(2026, 1, 5))
               + monthly("Apple", 1299, start=date(2026, 1, 20)))
        series = detect_series(txs)
        self.assertEqual(sorted(s.latest_cents for s in series), [999, 1299])

    def test_genuine_biweekly_not_split(self):
        txs = [tx(date(2026, 1, 2) + timedelta(days=14 * i),
                  "Iron Paradise Gym", 2499) for i in range(20)]
        (s,) = detect_series(txs)
        self.assertEqual(s.cadence.name, "every 2 weeks")

    def test_intro_pricing_one_series(self):
        txs = monthly("Hulu", lambda i: 399 if i < 3 else 799)
        (s,) = detect_series(txs)
        self.assertEqual(s.latest_cents, 799)
        self.assertTrue(any("trial/intro" in f for f in s.flags))

    def test_paused_and_resumed_flagged(self):
        txs = (monthly("Netflix", 1549, count=6)
               + monthly("Netflix", 1549, count=6, start=date(2026, 10, 15)))
        (s,) = detect_series(txs, as_of=date(2027, 3, 20))
        self.assertTrue(any("paused" in f for f in s.flags))

    def test_transit_pass_among_rides(self):
        txs = monthly("Transit", 9700) + [
            tx(date(2026, 1, 10) + timedelta(days=3 * i), "Transit", 350)
            for i in range(30)]
        (s,) = detect_series(txs)
        self.assertEqual(s.latest_cents, 9700)
        self.assertFalse(any("trial" in f for f in s.flags))

    def test_two_charges_tentative(self):
        txs = monthly("New Sub", 999, count=2, start=date(2026, 11, 15))
        (s,) = detect_series(txs, as_of=date(2026, 12, 20))
        self.assertLessEqual(s.confidence, 0.68)
        self.assertTrue(any("tentative" in f for f in s.flags))

    def test_seasonal_utility_annualized_on_average(self):
        amounts = [26000, 24000, 18000, 12000, 9000, 11000,
                   15000, 16000, 12000, 10000, 16000, 23000]
        (s,) = detect_series(monthly("Hydro Quebec", lambda i: amounts[i]))
        self.assertEqual(s.kind, "variable bill")
        self.assertLess(s.annualized_cents, s.latest_cents * 12)
        self.assertFalse(any("price" in f for f in s.flags))

    def test_fx_wobble_still_subscription(self):
        txs = monthly("Spotify",
                      lambda i: 1199 + [0, 23, -18, 41, -30, 12][i % 6])
        (s,) = detect_series(txs)
        self.assertEqual(s.kind, "subscription")

    def test_month_end_anchor(self):
        dates = [date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 31),
                 date(2026, 4, 30), date(2026, 5, 31), date(2026, 6, 30)]
        (s,) = detect_series([tx(d, "Netflix", 1549) for d in dates],
                             as_of=date(2026, 7, 1))
        self.assertEqual(s.next_expected, date(2026, 7, 31))


if __name__ == "__main__":
    unittest.main()
