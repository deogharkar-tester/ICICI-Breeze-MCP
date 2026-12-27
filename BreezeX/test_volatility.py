from datetime import datetime, timezone
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from breezex import BreezeX, InvalidExpiryError, MarketDataUnavailableError, ValidationError


class IVTests(TestCase):
    def setUp(self):
        self.chain = pd.DataFrame({"Strike Price": [95, 100, 105],
                                   "CE LTP": [10, 7, None], "PE LTP": [1, 5, 1]})
        self.chain.attrs.update(spot=100, atm=100, expiry="2026-12-29",
                                checked_at="2026-09-29T09:30", is_index=True)

    def test_mathworks_reference(self):
        # MathWorks blsimpv example, 0.25 year to expiry.
        iv = BreezeX.calculate_iv(100, 95, 10, "CALL", "2026-12-29",
                                   as_of="2026-09-29T09:30", risk_free_rate=.075)
        self.assertEqual(round(iv, 4), .3130)

    def test_dividend_call_and_put(self):
        for side, price in (("CE", 9.227005508154036), ("PE", 6.330080627549918)):
            iv = BreezeX.calculate_iv(100, 100, price, side, "2026-12-29", risk_free_rate=.05,
                                       dividend_yield=.02, as_of=datetime(2025, 12, 29, 10, tzinfo=timezone.utc))
            self.assertAlmostEqual(iv, .20, places=10)

    def test_expiry_cutoff(self):
        with self.assertRaises(InvalidExpiryError):
            BreezeX.calculate_iv(100, 100, .1, "CE", "2026-12-29",
                                 as_of="2026-12-29T15:30", risk_free_rate=0)
        stock = BreezeX.calculate_iv_chain(self.chain, risk_free_rate=0, is_index=False,
                                          as_of="2026-12-29T15:30")
        self.assertEqual(stock.attrs["expiry_time"].minute, 45)
        self.assertEqual(stock["CE IV Status"].iloc[1], "above_limit")

    def test_snapshot_and_missing(self):
        df = BreezeX.calculate_iv_chain(self.chain, risk_free_rate=.075)
        self.assertEqual(df.attrs["time_to_expiry_years"], .25)
        self.assertAlmostEqual(df.attrs["atm_iv"], (df["CE IV"][1]+df["PE IV"][1])/2)
        self.assertEqual(df["PE IV Status"][2], "outside_bounds")
        self.assertEqual(df["CE IV Status"][2], "missing_premium")
        self.assertNotIn("CE IV", self.chain)
        self.chain.loc[1, "PE LTP"] = 0
        self.assertIsNone(BreezeX.calculate_iv_chain(self.chain, risk_free_rate=.075).attrs["atm_iv"])

    def test_bounds(self):
        def solve(p):
            return BreezeX.calculate_iv(100, 95, p, "CE", "2026-12-29",
                                        as_of="2026-09-29T09:30", risk_free_rate=0)
        self.assertEqual(solve(5), 0)
        for price in (4, 100, 101):
            with self.assertRaises(MarketDataUnavailableError):
                solve(price)
        for price in (0, -1, True, float("inf"), float("nan")):
            with self.assertRaises(ValidationError):
                solve(price)

    def test_single_fetch(self):
        client = BreezeX(api_key="a", api_secret="b", session_token="c", auto_refresh=False,
                         instrument_dir=self.enterContext(TemporaryDirectory()))
        with patch.object(client, "get_advanced_option_chain", return_value=(100, self.chain)) as fetch:
            with self.assertRaises(ValidationError):
                client.get_iv_chain("NIFTY", risk_free_rate=True)
            result = client.get_iv_chain("NIFTY", expiry=1, num_strikes=1, risk_free_rate=.075)
            self.assertEqual(result.attrs["atm"], 100)
            fetch.assert_called_once_with("NIFTY", "INDEX", 1, 1)
