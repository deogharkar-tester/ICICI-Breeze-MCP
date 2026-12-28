from datetime import date
from decimal import Decimal
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import (BreezeX, InvalidContractError, InvalidExpiryError,
                     MarketDataUnavailableError, ValidationError, contracts)


class StrikeSelectionTests(TestCase):
    def setUp(self):
        self.t = BreezeX(api_key="a", api_secret="b", session_token="c", auto_refresh=False,
                         instrument_dir=self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("breezex.contracts.today", return_value=date(2026, 12, 27)))
        self.day = date(2026, 12, 29)
        self.book = contracts._Book(True)
        self.book[self.day] = {(side, Decimal(k)): 65 for side in ("call", "put")
                               for k in ("80", "97.5", "100", "105", "115")}
        self.book[date(2027, 1, 5)] = {("call", Decimal(120)): 65, ("put", Decimal(120)): 65}
        self.enterContext(patch("breezex.contracts._book", return_value=("NIFTY", self.book)))
        self.fetch = self.enterContext(patch.object(self.t, "get_ltp_data", return_value={"NIFTY": 101}))

    def test_auto_spot_and_keyword_signature(self):
        self.assertEqual(self.t.ATM_Strike_Selection(Underlying="NIFTY", Expiry=0),
                         ("NIFTY 29 DEC 2026 100 CALL", "NIFTY 29 DEC 2026 100 PUT", 100))
        self.fetch.assert_called_once_with("NIFTY")

    def test_counts_and_decimal_symbols(self):
        itm = self.t.ITM_Strike_Selection("NIFTY", self.day, ITM_count=1, spot_price=100)
        self.assertEqual(itm, ("NIFTY 29 DEC 2026 97.5 CALL", "NIFTY 29 DEC 2026 105 PUT", 97.5, 105))
        otm = self.t.OTM_Strike_Selection(Underlying="NIFTY", Expiry=0, OTM_count=2, spot_price=100)
        self.assertEqual(otm[2:], (115, 80))
        self.fetch.assert_not_called()

    def test_tie_and_expiry(self):
        self.assertEqual(self.t.ATM_Strike_Selection("NIFTY", spot_price=102.5)[2], 100)
        self.assertEqual(self.t.ATM_Strike_Selection("NIFTY", 1, spot_price=102.5)[2], 120)
        with self.assertRaises(InvalidExpiryError):
            self.t.ATM_Strike_Selection("NIFTY", 2)

    def test_missing_leg(self):
        del self.book[self.day]["put", Decimal(105)]
        self.assertEqual(self.t.ATM_Strike_Selection("NIFTY", spot_price=106)[2], 100)
        self.assertEqual(self.t.OTM_Strike_Selection("NIFTY", spot_price=106)[2:], (115, 97.5))
        self.assertEqual(self.t.ITM_Strike_Selection("NIFTY", spot_price=106)[2:], (97.5, 115))
        self.book[self.day] = {("call", Decimal(100)): 65}
        with self.assertRaises(MarketDataUnavailableError):
            self.t.ATM_Strike_Selection("NIFTY")

    def test_invalid_inputs(self):
        for level in (True, 0, -1, 1.5, "1"):
            with self.assertRaises(InvalidContractError):
                self.t.ITM_Strike_Selection("NIFTY", 0, level)
        for spot in (False, 0, -1, float("nan"), float("inf")):
            with self.assertRaises(ValidationError):
                self.t.ATM_Strike_Selection("NIFTY", spot_price=spot)
        with self.assertRaises(InvalidContractError):
            self.t.OTM_Strike_Selection("NIFTY", 0, 3, spot_price=100)
        self.fetch.assert_not_called()
