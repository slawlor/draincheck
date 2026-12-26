import unittest
from datetime import date

from draincheck.ofx import (
    looks_like_ofx,
    looks_like_qif,
    parse_ofx_text,
    parse_qif_text,
)

OFX_SGML_BANK = """OFXHEADER:100
DATA:OFXSGML
VERSION:102
SECURITY:NONE
ENCODING:USASCII
CHARSET:1252
COMPRESSION:NONE
OLDFILEUID:NONE
NEWFILEUID:NONE

<OFX>
<BANKMSGSRSV1>
<STMTTRNRS>
<STMTRS>
<CURDEF>USD
<BANKTRANLIST>
<DTSTART>20260101
<DTEND>20260131
<STMTTRN>
<TRNTYPE>DEBIT
<DTPOSTED>20260105
<TRNAMT>-15.49
<FITID>20260105001
<NAME>NETFLIX
<MEMO>NETFLIX.COM
</STMTTRN>
<STMTTRN>
<TRNTYPE>CREDIT
<DTPOSTED>20260115
<TRNAMT>3000.00
<FITID>20260115001
<NAME>PAYROLL DEPOSIT
</STMTTRN>
<STMTTRN>
<TRNTYPE>POS
<DTPOSTED>20260120
<TRNAMT>-42.00
<FITID>20260120001
<NAME>IRON PARADISE GYM
<MEMO>Monthly membership
</STMTTRN>
</BANKTRANLIST>
</STMTRS>
</STMTTRNRS>
</BANKMSGSRSV1>
</OFX>
"""

OFX_XML_CC = """<?xml version="1.0" encoding="UTF-8"?>
<?OFX OFXHEADER="200" VERSION="211" SECURITY="NONE" OLDFILEUID="NONE" NEWFILEUID="NONE"?>
<OFX>
  <CREDITCARDMSGSRSV1>
    <CCSTMTTRNRS>
      <CCSTMTRS>
        <CURDEF>USD</CURDEF>
        <BANKTRANLIST>
          <STMTTRN>
            <TRNTYPE>DEBIT</TRNTYPE>
            <DTPOSTED>20260203120000[-5:EST]</DTPOSTED>
            <TRNAMT>-11.99</TRNAMT>
            <FITID>abc123</FITID>
            <NAME>SPOTIFY</NAME>
            <MEMO>Spotify Premium</MEMO>
          </STMTTRN>
          <STMTTRN>
            <TRNTYPE>PAYMENT</TRNTYPE>
            <DTPOSTED>20260210</DTPOSTED>
            <TRNAMT>250.00</TRNAMT>
            <FITID>abc124</FITID>
            <NAME>PAYMENT THANK YOU</NAME>
          </STMTTRN>
          <STMTTRN>
            <TRNTYPE>DEBIT</TRNTYPE>
            <DTPOSTED>20260212</DTPOSTED>
            <TRNAMT>-6.50</TRNAMT>
            <FITID>abc125</FITID>
            <NAME>BEN &amp; JERRY&#39;S</NAME>
          </STMTTRN>
        </BANKTRANLIST>
      </CCSTMTRS>
    </CCSTMTTRNRS>
  </CREDITCARDMSGSRSV1>
</OFX>
"""

QIF_BANK = """!Type:Bank
D01/05/2026
T-15.49
PNetflix
LSubscriptions
^
D01/15/2026
T3,000.00
PPayroll Deposit
LIncome:Salary
^
D01/16/2026
T-500.00
PTransfer to Savings
L[Savings]
^
D01/20/2026
T(42.00)
PIron Paradise Gym
MMembership dues
LHealth:Gym
^
"""

QIF_CCARD = """!Account
NMy Visa
TCCard
^
!Type:CCard
D02/03/2026
T-11.99
U-11.99
PSpotify
LSubscriptions
^
D02/10/2026
T250.00
PPayment Thank You
^
D02/12'26
U-9.99
MCloud storage
^
"""


class TestParseOfxSgml(unittest.TestCase):
    def test_bank_sgml_expenses_only(self):
        txs = parse_ofx_text(OFX_SGML_BANK)
        self.assertEqual(len(txs), 2)
        netflix, gym = txs
        self.assertEqual(netflix.date, date(2026, 1, 5))
        self.assertEqual(netflix.merchant, "Netflix")
        self.assertEqual(netflix.amount_cents, 1549)
        # NAME is contained in MEMO, so the fuller memo is the description.
        self.assertEqual(netflix.description, "NETFLIX.COM")
        self.assertEqual(gym.date, date(2026, 1, 20))
        self.assertEqual(gym.merchant, "Iron Paradise Gym")
        self.assertEqual(gym.amount_cents, 4200)
        # Distinct name/memo are combined; merchant still comes from NAME.
        self.assertEqual(gym.description, "IRON PARADISE GYM - Monthly membership")

    def test_credit_card_xml(self):
        txs = parse_ofx_text(OFX_XML_CC)
        self.assertEqual(len(txs), 2)
        spotify, ice_cream = txs
        self.assertEqual(spotify.date, date(2026, 2, 3))
        self.assertEqual(spotify.merchant, "Spotify")
        self.assertEqual(spotify.amount_cents, 1199)
        # Entities are decoded in the description.
        self.assertEqual(ice_cream.description, "BEN & JERRY'S")
        self.assertEqual(ice_cream.amount_cents, 650)

    def test_positive_debit_type_is_money_out(self):
        text = (
            "<OFX><STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260105"
            "<TRNAMT>11.99<NAME>SPOTIFY</STMTTRN></OFX>"
        )
        txs = parse_ofx_text(text)
        self.assertEqual(len(txs), 1)
        self.assertEqual(txs[0].amount_cents, 1199)

    def test_credit_types_and_zero_skipped(self):
        text = """<OFX>
        <STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20260105<TRNAMT>-20.00<NAME>REFUND REVERSAL</STMTTRN>
        <STMTTRN><TRNTYPE>INT<DTPOSTED>20260106<TRNAMT>1.23<NAME>INTEREST</STMTTRN>
        <STMTTRN><TRNTYPE>DIV<DTPOSTED>20260107<TRNAMT>4.56<NAME>DIVIDEND</STMTTRN>
        <STMTTRN><TRNTYPE>DEP<DTPOSTED>20260108<TRNAMT>100.00<NAME>DEPOSIT</STMTTRN>
        <STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260109<TRNAMT>0.00<NAME>ZERO</STMTTRN>
        </OFX>"""
        self.assertEqual(parse_ofx_text(text), [])

    def test_date_variants(self):
        text = """<OFX>
        <STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260105<TRNAMT>-1.00<NAME>A STORE</STMTTRN>
        <STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260106123045<TRNAMT>-2.00<NAME>B STORE</STMTTRN>
        <STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260107120000[-5:EST]<TRNAMT>-3.00<NAME>C STORE</STMTTRN>
        <STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260108[+1:CET]<TRNAMT>-4.00<NAME>D STORE</STMTTRN>
        <STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260109120000.000[-5:EST]<TRNAMT>-5.00<NAME>E STORE</STMTTRN>
        </OFX>"""
        txs = parse_ofx_text(text)
        self.assertEqual(
            [t.date for t in txs],
            [date(2026, 1, d) for d in (5, 6, 7, 8, 9)],
        )

    def test_comma_decimal_and_thousands_amounts(self):
        text = """<OFX>
        <STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260105<TRNAMT>-15,49<NAME>NETFLIX</STMTTRN>
        <STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260106<TRNAMT>-1.234,56<NAME>BIG STORE</STMTTRN>
        <STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260107<TRNAMT>-1,234.56<NAME>OTHER STORE</STMTTRN>
        </OFX>"""
        txs = parse_ofx_text(text)
        self.assertEqual([t.amount_cents for t in txs], [1549, 123456, 123456])

    def test_memo_fallback_and_generic_name(self):
        text = """<OFX>
        <STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260105<TRNAMT>-15.49<MEMO>NETFLIX.COM</STMTTRN>
        <STMTTRN><TRNTYPE>POS<DTPOSTED>20260106<TRNAMT>-11.99<NAME>POS PURCHASE<MEMO>SPOTIFY</STMTTRN>
        </OFX>"""
        txs = parse_ofx_text(text)
        self.assertEqual(txs[0].merchant, "Netflix")
        self.assertEqual(txs[1].merchant, "Spotify")

    def test_payee_aggregate_name(self):
        text = """<OFX><STMTTRN>
        <TRNTYPE>DEBIT</TRNTYPE><DTPOSTED>20260105</DTPOSTED>
        <TRNAMT>-15.49</TRNAMT>
        <PAYEE><NAME>NETFLIX</NAME><ADDR1>Somewhere</ADDR1></PAYEE>
        </STMTTRN></OFX>"""
        txs = parse_ofx_text(text)
        self.assertEqual(txs[0].merchant, "Netflix")

    def test_malformed_ofx_raises(self):
        with self.assertRaises(ValueError):
            parse_ofx_text("")
        with self.assertRaises(ValueError):
            parse_ofx_text("Date,Description,Amount\n2026-01-05,NETFLIX,-15.49\n")
        with self.assertRaises(ValueError):
            parse_ofx_text(
                "<OFX><STMTTRN><TRNTYPE>DEBIT<DTPOSTED>not-a-date"
                "<TRNAMT>lots<NAME>NETFLIX</STMTTRN></OFX>"
            )
        with self.assertRaises(ValueError):
            parse_ofx_text("<OFX><BANKMSGSRSV1></BANKMSGSRSV1></OFX>")


class TestParseQif(unittest.TestCase):
    def test_bank_expenses_only(self):
        txs = parse_qif_text(QIF_BANK)
        # Deposit and the [Savings] internal transfer are skipped.
        self.assertEqual(len(txs), 2)
        netflix, gym = txs
        self.assertEqual(netflix.date, date(2026, 1, 5))
        self.assertEqual(netflix.merchant, "Netflix")
        self.assertEqual(netflix.amount_cents, 1549)
        # Parentheses amount is a negative (expense).
        self.assertEqual(gym.date, date(2026, 1, 20))
        self.assertEqual(gym.merchant, "Iron Paradise Gym")
        self.assertEqual(gym.amount_cents, 4200)
        self.assertEqual(gym.description, "Iron Paradise Gym - Membership dues")

    def test_credit_card_section(self):
        txs = parse_qif_text(QIF_CCARD)
        # Card payment (positive) skipped; !Account header block ignored.
        self.assertEqual(len(txs), 2)
        spotify, cloud = txs
        self.assertEqual(spotify.merchant, "Spotify")
        self.assertEqual(spotify.amount_cents, 1199)
        # U-only amount, memo-only description, MM/DD'YY date.
        self.assertEqual(cloud.date, date(2026, 2, 12))
        self.assertEqual(cloud.description, "Cloud storage")
        self.assertEqual(cloud.amount_cents, 999)

    def test_thousands_commas_and_zero(self):
        text = """!Type:Bank
D01/05/2026
T-1,234.56
PBig Store
^
D01/06/2026
T0.00
PZero Store
^
"""
        txs = parse_qif_text(text)
        self.assertEqual(len(txs), 1)
        self.assertEqual(txs[0].amount_cents, 123456)

    def test_dayfirst_inference(self):
        text = """!Type:Bank
D13/01/2026
T-15.49
PNetflix
^
D05/02/2026
T-11.99
PSpotify
^
"""
        txs = parse_qif_text(text)
        self.assertEqual(txs[0].date, date(2026, 1, 13))
        # First component > 12 elsewhere makes the whole file day-first.
        self.assertEqual(txs[1].date, date(2026, 2, 5))

    def test_monthfirst_by_default(self):
        text = "!Type:Bank\nD05/02/2026\nT-11.99\nPSpotify\n^\n"
        txs = parse_qif_text(text)
        self.assertEqual(txs[0].date, date(2026, 5, 2))

    def test_multiple_sections(self):
        txs = parse_qif_text(QIF_BANK + QIF_CCARD.split("!Type:CCard", 1)[1].join(
            ["!Type:CCard", ""]
        ))
        self.assertEqual(
            [t.merchant for t in txs],
            ["Netflix", "Iron Paradise Gym", "Spotify", "Cloud Storage"],
        )

    def test_malformed_qif_raises(self):
        with self.assertRaises(ValueError):
            parse_qif_text("")
        with self.assertRaises(ValueError):
            parse_qif_text("Date,Description,Amount\n2026-01-05,NETFLIX,-15.49\n")
        with self.assertRaises(ValueError):
            parse_qif_text("!Type:Invst\nD01/05/2026\nNBuy\nYACME\n^\n")
        with self.assertRaises(ValueError):
            parse_qif_text("!Type:Bank\nDnot-a-date\nTlots\nPNetflix\n^\n")


class TestLooksLike(unittest.TestCase):
    def test_looks_like_ofx(self):
        self.assertTrue(looks_like_ofx(OFX_SGML_BANK))
        self.assertTrue(looks_like_ofx(OFX_XML_CC))
        self.assertFalse(looks_like_ofx(QIF_BANK))
        self.assertFalse(looks_like_ofx(""))
        self.assertFalse(looks_like_ofx("Date,Description,Amount\n"))

    def test_looks_like_qif(self):
        self.assertTrue(looks_like_qif(QIF_BANK))
        self.assertTrue(looks_like_qif(QIF_CCARD))
        self.assertFalse(looks_like_qif(OFX_SGML_BANK))
        self.assertFalse(looks_like_qif(""))
        self.assertFalse(looks_like_qif("Date,Description,Amount\n"))


if __name__ == "__main__":
    unittest.main()
