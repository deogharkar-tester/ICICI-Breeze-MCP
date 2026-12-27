from datetime import date
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import (BreezeX, api, AuthenticationError, InvalidResponseError,
                     InvalidSymbolError, MarketDataUnavailableError, NetworkError,
                     RateLimitError, ValidationError)


def quote(code, price):
    return {"data": [dict(stock_code=code, exchange_code="NSE", ltp=price, ltt="sample")]}


class MultiLtpTests(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.t = BreezeX(api_key="key", api_secret="secret", session_token="login",
                         auto_refresh=False, instrument_dir=folder)
        self.sleep = self.enterContext(patch("breezex.market_data.sleep"))
        self.fetch = self.enterContext(patch.object(api, "quote"))

    def test_alias_order_and_pacing(self):
        self.fetch.side_effect = [quote("ICIBAN", "100"), quote("NIFTY", 200)]
        names = ["ICICIBANK", "NIFTY", "iciban", "ICICIBANK", "NIFTY 50"]
        data = self.t.get_ltp_data(iter(names))
        self.assertEqual(list(data.items()), [("ICICIBANK", 100), ("NIFTY", 200),
                                              ("iciban", 100), ("NIFTY 50", 200)])
        self.assertEqual(self.fetch.call_count, 2)
        self.sleep.assert_called_once_with(2.0)

    def test_no_cross_call_cache(self):
        self.fetch.side_effect = [quote("NIFTY", 100), quote("NIFTY", 101)]
        self.assertEqual(self.t.get_ltp_data("NIFTY"), {"NIFTY": 100})
        self.assertEqual(self.t.get_ltp_data(["NIFTY"]), {"NIFTY": 101})
        self.sleep.assert_not_called()

    def test_distinct_options(self):
        def response(**args):
            row = dict(stock_code="NIFTY", exchange_code="NFO", ltp=args["strike"],
                       expiry_date="29-Dec-2026", right="C", strike_price=args["strike"])
            return {"data": [row]}
        self.fetch.side_effect = response
        with patch.object(self.t, "_contract", side_effect=lambda name: dict(
                symbol="NIFTY", product="options", expiry=date(2026, 12, 29),
                side="call", strike=int(name))):
            self.assertEqual(self.t.get_ltp_data(["25000", "25100"], interval=0),
                             {"25000": 25000, "25100": 25100})
        self.assertEqual(self.fetch.call_count, 2)

    def test_strict_prevalidation(self):
        with self.assertRaises(InvalidSymbolError):
            self.t.get_ltp_data(["NIFTY", " "])
        for value in (-1, True, float("nan"), "2"):
            with self.assertRaises(ValidationError):
                self.t.get_ltp_data("NIFTY", interval=value)
        self.assertEqual(self.t.get_ltp_data([]), {})
        self.fetch.assert_not_called()

    def test_report(self):
        self.fetch.side_effect = [quote("NIFTY", 12), {"data": []}, InvalidSymbolError("private")]
        data = self.t.get_ltp_report(["NIFTY", " ", "MISSING", "BAD", "NIFTY 50"], interval=0.5)
        self.assertEqual(data["NIFTY"], {"status": "ok", "ltp": 12, "ltt": "sample"})
        self.assertIsNot(data["NIFTY"], data["NIFTY 50"])
        self.assertEqual(data["MISSING"]["status"], "market_data_unavailable")
        self.assertIsNone(data["BAD"]["ltp"])
        self.assertNotIn("private", str(data))
        self.assertEqual(self.sleep.call_count, 2)

    def test_bad_prices(self):
        for value in [None, "NA", 0, "0.00"]:
            self.fetch.return_value = quote("NIFTY", value)
            with self.assertRaises(MarketDataUnavailableError):
                self.t.get_ltp_data("NIFTY")
        for value in [-1, "nan", True, "inf"]:
            self.fetch.return_value = quote("NIFTY", value)
            with self.assertRaises(InvalidResponseError):
                self.t.get_ltp_data("NIFTY")

    def test_global_errors_stop_report(self):
        for error in (RateLimitError, AuthenticationError, NetworkError):
            self.fetch.side_effect = error("blocked")
            with self.assertRaises(error):
                self.t.get_ltp_report(["NIFTY", "ICIBAN"])
        self.assertEqual(self.fetch.call_count, 3)
