import tempfile
import unittest
from datetime import date
from pathlib import Path

from draincheck.parse import normalize_merchant, parse_amount, parse_files


def write_csv(text: str) -> Path:
    tmp = tempfile.NamedTemporaryFile(
        "w", suffix=".csv", delete=False, encoding="utf-8"
    )
    tmp.write(text)
    tmp.close()
    return Path(tmp.name)


class TestNormalizeMerchant(unittest.TestCase):
    def test_processor_prefix_and_store_number(self):
        self.assertEqual(normalize_merchant("SQ *BLUE BOTTLE #4821"), "Blue Bottle")

    def test_known_services(self):
        self.assertEqual(normalize_merchant("NETFLIX.COM"), "Netflix")
        self.assertEqual(normalize_merchant("APPLE.COM/BILL"), "Apple")
        self.assertEqual(normalize_merchant("AMZN PRIME*2K4XYZ"), "Amazon Prime")
        self.assertEqual(normalize_merchant("PAYPAL *SPOTIFY"), "Spotify")

    def test_generic_merchant(self):
        self.assertEqual(
            normalize_merchant("IRON PARADISE GYM 800-555-1234"),
            "Iron Paradise Gym",
        )


class TestParseAmount(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(parse_amount("-15.49"), -1549)
        self.assertEqual(parse_amount("$1,234.56"), 123456)
        self.assertEqual(parse_amount("(42.00)"), -4200)
        self.assertEqual(parse_amount("17.99 CR"), -1799)
        self.assertIsNone(parse_amount(""))
        self.assertIsNone(parse_amount("n/a"))


class TestParseFiles(unittest.TestCase):
    def test_bank_negative_expenses(self):
        path = write_csv(
            "Date,Description,Amount\n"
            "2026-01-12,NETFLIX.COM,-15.49\n"
            "2026-01-15,PAYROLL DEPOSIT,3000.00\n"
        )
        result = parse_files([path])
        self.assertEqual(len(result.transactions), 1)
        self.assertEqual(result.transactions[0].merchant, "Netflix")
        self.assertEqual(result.transactions[0].amount_cents, 1549)

    def test_credit_card_positive_charges(self):
        path = write_csv(
            "Transaction Date,Merchant,Amount\n"
            "01/12/2026,SPOTIFY,11.99\n"
            "02/12/2026,SPOTIFY,11.99\n"
            "03/12/2026,SPOTIFY,11.99\n"
            "03/15/2026,PAYMENT THANK YOU,-200.00\n"
        )
        result = parse_files([path])
        self.assertEqual(len(result.transactions), 3)
        self.assertTrue(all(t.amount_cents == 1199 for t in result.transactions))

    def test_debit_credit_columns_semicolon_dayfirst(self):
        path = write_csv(
            "Date;Description;Debit;Credit\n"
            "25/01/2026;HULU;7.99;\n"
            "26/01/2026;SALARY;;3000.00\n"
        )
        result = parse_files([path])
        self.assertEqual(len(result.transactions), 1)
        self.assertEqual(result.transactions[0].date, date(2026, 1, 25))

    def test_preamble_lines_skipped(self):
        path = write_csv(
            "Account summary for chequing\n"
            "Exported 2026-12-01\n"
            "Date,Description,Amount\n"
            "2026-11-03,SPOTIFY,-11.99\n"
        )
        result = parse_files([path])
        self.assertEqual(len(result.transactions), 1)

    def test_overlapping_exports_deduped(self):
        text = (
            "Date,Description,Amount\n"
            "2026-01-12,NETFLIX.COM,-15.49\n"
            "2026-02-12,NETFLIX.COM,-15.49\n"
        )
        result = parse_files([write_csv(text), write_csv(text)])
        self.assertEqual(len(result.transactions), 2)
        self.assertEqual(result.duplicates_removed, 2)

    def test_bad_headers_raise(self):
        path = write_csv("Foo,Bar\n1,2\n")
        with self.assertRaises(ValueError):
            parse_files([path])


if __name__ == "__main__":
    unittest.main()
