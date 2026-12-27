from datetime import date
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import (BreezeX, InvalidContractError, InvalidExpiryError, InvalidInstrumentMasterError,
                     InvalidSymbolError, MarketDataUnavailableError, ValidationError)
from breezex import stream_tokens
from test_instrument_frame import fixture


class TokenTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.enterContext(patch("breezex.contracts.today", return_value=date(2026, 12, 27)))
        self.t = BreezeX(instrument_dir=root, api_key="app", api_secret="secret", session_token="login")
        self.fetch = self.enterContext(patch("breezex.api.fetch", side_effect=AssertionError("broker read")))

    def test_batch(self):
        names = ["NIFTY", "NIFTY 50", "BANKNIFTY", "RELIANCE", "RELIND", "RELIANCE"]
        result = self.t.get_ws_tokens(names)
        self.assertEqual(list(result), list(dict.fromkeys(names)))
        self.assertEqual(list(result.values()), ["4.1!NIFTY 50", "4.1!NIFTY 50", "4.1!NIFTY BANK",
                                                 "4.1!0012", "4.1!0012"])
        self.assertEqual(self.t.get_instrument_token("RELIANCE"), "0012")
        self.assertEqual(self.t.get_ws_token("RELIANCE", feed="depth"), "4.2!0012")
        self.assertFalse(self.t.is_ws_connected())

    def test_derivatives(self):
        self.assertEqual(self.t.get_ws_token("NIFTY", expiry=0), "4.1!3")
        self.assertEqual(self.t.get_ws_token("NIFTY 29 DEC 2026 25000 CALL"), "4.1!1")
        self.assertEqual(self.t.get_ws_token("NIFTY", expiry=0, strike=25000, side="PE"), "4.1!2")
        self.assertEqual(self.t.get_ws_token("RELIANCE", expiry="2026-12-29", strike=1200.5,
                                             side="put", feed="depth"), "4.2!6")
        self.assertEqual(self.t.get_ws_token(self.t.get_future_script("RELIANCE")), "4.1!5")

    def test_invalid_inputs(self):
        with self.assertRaises(InvalidContractError):
            self.t.get_ws_token("NIFTY", feed="depth")
        with self.assertRaises(InvalidContractError):
            self.t.get_ws_token("NIFTY", expiry=0, side="CE", strike=12345)
        with self.assertRaises(InvalidExpiryError):
            self.t.get_ws_token("NIFTY", expiry="2026-12-22")
        with self.assertRaises(InvalidSymbolError):
            self.t.get_ws_tokens(["NIFTY", "UNKNOWN"])
        with self.assertRaises(ValidationError):
            self.t.get_ws_token("RELIANCE", feed="bad")

    def test_bad_master(self):
        key = ("RELIND", None, None, None)
        for token, count, exc in [("0", 1, MarketDataUnavailableError), ("NA", 1, MarketDataUnavailableError),
                                  ("123", 2, InvalidInstrumentMasterError)]:
            with patch.object(stream_tokens, "_lookup", return_value=({key: (token, False)}, {token: count})):
                with self.assertRaises(exc):
                    self.t.get_ws_token("RELIANCE")
        with patch.object(stream_tokens, "status", return_value={"fresh": False}):
            with self.assertRaises(InvalidInstrumentMasterError):
                self.t.get_ws_token("RELIANCE")

    def test_refresh(self):
        original = stream_tokens._rows
        def changed(path):
            for row in original(path):
                if row["token"] == "0012":
                    row["token"] = "123"
                yield row
        self.assertEqual(self.t.get_ws_token("RELIANCE"), "4.1!0012")
        self.t.refresh_instruments()
        with patch.object(stream_tokens, "_rows", side_effect=changed):
            self.assertEqual(self.t.get_ws_token("RELIANCE"), "4.1!123")
