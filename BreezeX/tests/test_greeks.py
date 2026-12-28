from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import pandas as pd
from breezex import (BreezeX, InvalidExpiryError, MarketDataUnavailableError, ValidationError)


class GreeksTests(TestCase):
    def setUp(self):
        self.client = BreezeX(api_key="k", api_secret="s", session_token="t", auto_refresh=False,
                              instrument_dir=self.enterContext(TemporaryDirectory()))
        self.chain = pd.DataFrame({"Strike Price": [95, 100, 105], "CE LTP": [10, 7, None],
                                   "PE LTP": [1, 5, 1]})
        self.chain.attrs.update(spot=100, atm=100, expiry="2026-12-29", is_index=True,
                                checked_at="2026-09-29T09:30")

    def test_reference(self):
        for side, expected in (("CE", .5955), ("PUT", -.4045)):
            result = self.client.calculate_greeks(50, 50, side, "2026-12-29", risk_free_rate=.10,
                                                   iv=.30, as_of="2026-09-29T09:30")
            self.assertEqual(round(result["delta"], 4), expected)

    def test_dividends_and_units(self):
        for side, price, delta, theta, rho in (
                ("CE", 9.227005508154036, .5868511461, -5.089318914, .49458109),
                ("PE", 6.330080627549918, -.3933475272, -2.293569139, -.45664833)):
            g = self.client.calculate_greeks(100, 100, side, "2026-12-29", option_price=price,
                                             risk_free_rate=.05, dividend_yield=.02, as_of="2025-12-29T15:30")
            for key, value in dict(iv=.2, delta=delta, gamma=.018950579, theta=theta/365,
                                   vega=.379011575, rho=rho).items():
                self.assertAlmostEqual(g[key], value, places=7)

    def test_snapshot(self):
        with patch.object(self.client, "get_advanced_option_chain", return_value=(100, self.chain)) as fetch:
            df = self.client.get_greeks_chain("NIFTY", risk_free_rate=.075)
            local = self.client.calculate_greeks_chain(self.chain, risk_free_rate=.075)
            fetch.assert_called_once()
        pd.testing.assert_frame_equal(df, local)
        self.assertNotIn("CE Delta", self.chain)
        self.assertTrue(pd.isna(df["CE Delta"].iloc[2]))
        self.assertTrue(pd.isna(df["PE Vega"].iloc[2]))
        self.assertGreater(df["CE Rho"].iloc[1], 0)
        self.assertLess(df["PE Rho"].iloc[1], 0)

    def test_target(self):
        frame = pd.DataFrame({"Strike Price": [110, 100, 90], "CE Delta": [.2, .4, None],
                              "PE Delta": [-.8, -.6, -.3]})
        self.assertEqual(self.client.select_by_delta(frame, "CE", .3, tolerance=.1)["strike"], 100)
        for value in (-.3, .3):
            self.assertEqual(self.client.select_by_delta(frame, "PE", value)["delta"], -.3)
        with self.assertRaises(MarketDataUnavailableError):
            self.client.select_by_delta(frame, "CE", .3, tolerance=.01)
        with self.assertRaises(ValidationError):
            self.client.select_by_delta(frame, "CE", -.3)
        frame["PE Delta"] = None
        with self.assertRaises(MarketDataUnavailableError):
            self.client.select_by_delta(frame, "PE", .3)

    def test_invalid_inputs(self):
        for opts in ({}, dict(iv=0), dict(iv=.3, option_price=10)):
            with self.assertRaises(ValidationError):
                self.client.calculate_greeks(100, 100, "CE", "2026-12-29",
                                             risk_free_rate=.05, as_of="2026-01-01", **opts)
        with self.assertRaises(InvalidExpiryError):
            self.client.calculate_greeks(100, 100, "CE", "2026-12-29", iv=.2,
                                         risk_free_rate=.05, as_of="2026-12-29T15:30")
