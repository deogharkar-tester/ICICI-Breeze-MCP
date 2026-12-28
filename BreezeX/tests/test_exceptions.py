import unittest
from unittest.mock import patch

import breezex as bx


class ExceptionTests(unittest.TestCase):
    def setUp(self):
        self.t = bx.BreezeX(auto_refresh=False, api_key="app", api_secret="secret", session_token="login")
        self.fetch = self.enterContext(patch.object(bx.api, "fetch"))

    def history(self, timeframe="5", start="2026-12-24"):
        return self.t.get_long_term_historical_data("NIFTY", "INDEX", timeframe, start, "2026-12-24")

    def chain(self):
        return self.t.get_option_chain("NIFTY", "INDEX", "2026-12-29")

    def test_validation_before_network(self):
        for error, action in [
            (bx.InvalidSymbolError, lambda: self.t.get_quote(None)),
            (bx.InvalidSymbolError, lambda: self.t.get_ltp_data(["NIFTY", " "])),
            (bx.InvalidExpiryError, lambda: self.t.get_quote("NIFTY", expiry="2026-02-30")),
            (bx.InvalidExpiryError, lambda: self.t.get_quote("NIFTY", expiry=-1)),
            (bx.InvalidContractError, lambda: self.t.get_quote("NIFTY", expiry="2026-12-29", side="CE", strike=-1)),
            (bx.InvalidContractError, lambda: self.t.get_margins("INVALID")),
            (bx.InvalidTimeframeError, lambda: self.history("PRIVATE")),
            (bx.InvalidTimeframeError, lambda: self.history(376)),
            (bx.InvalidDateRangeError, lambda: self.history(start="PRIVATE")),
            (bx.InvalidDateRangeError, lambda: self.t.get_orderbook(start="PRIVATE")),
        ]:
            with self.subTest(error=error), self.assertRaises(error) as caught:
                action()
            self.assertIsInstance(caught.exception, ValueError)
            self.assertIsInstance(caught.exception, bx.BreezeXError)
            self.assertNotIn("PRIVATE", str(caught.exception))
        self.fetch.assert_not_called()

    def test_empty(self):
        self.fetch.side_effect = [{"session_token": "issued"}, [], [], []]
        for action in (self.chain, lambda: self.t.get_quote("NIFTY")):
            with self.assertRaises(bx.MarketDataUnavailableError) as caught:
                action()
            self.assertIsInstance(caught.exception, LookupError)
        self.assertTrue(self.history().empty)

    def test_malformed(self):
        self.fetch.side_effect = [{"session_token": "issued"}, [{"strike_price": "PRIVATE"}],
                                  [{"datetime": "PRIVATE"}], [{"exchange_code": "NSE",
                                  "stock_code": "NIFTY", "ltp": "PRIVATE"}], {"key": "PRIVATE"}]
        for action in (self.chain, self.history, lambda: self.t.get_ltp_data("NIFTY"), self.t.get_positions):
            with self.assertRaises(bx.InvalidResponseError) as caught:
                action()
            self.assertNotIn("PRIVATE", str(caught.exception))

    def test_truncation(self):
        self.fetch.side_effect = [{"session_token": "issued"}, [{}] * 1000]
        with self.assertRaises(bx.IncompleteHistoryError):
            self.history()

    def test_broker_translation(self):
        for message, expected in [
            ("Invalid stock code", bx.InvalidSymbolError),
            ("Invalid expiry date", bx.InvalidExpiryError),
            ("Invalid interval", bx.InvalidTimeframeError),
            ("No Data Found", bx.MarketDataUnavailableError),
            ("unknown rejection", bx.BrokerError),
        ]:
            error = bx.exceptions.rejection("quotes", {"500"}, message + " PRIVATE")
            self.assertIsInstance(error, expected)
            self.assertNotIn("PRIVATE", str(error))
