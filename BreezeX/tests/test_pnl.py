from datetime import datetime
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase
from unittest.mock import Mock, patch

from breezex import BreezeX, InvalidResponseError, MarketDataUnavailableError, ValidationError, api
from breezex.trading_calendar import IST
from checks._fixtures import fixture

CALL = "NIFTY 29 DEC 2026 25000 CALL"


class PnlTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.enterContext(patch("breezex.trading_calendar._now",
                                return_value=datetime(2026, 12, 28, 10, tzinfo=IST)))
        self.enterContext(patch.object(api, "fetch", side_effect=AssertionError("Unexpected request")))
        self.t = BreezeX(api_key="a", api_secret="b", session_token="c", instrument_dir=root)
        self.cash = dict(exchange_code="NSE", stock_code="RELIND", product_type="Cash",
                         quantity="5", action="Buy", average_price="100", ltp="999")
        self.read = self.enterContext(patch.object(api, "positions", return_value={"data": [self.cash]}))

    def fill(self, side, units, price, reference=None):
        return self.t.place_order("RELIANCE", exchange="NSE", transaction_type=side, quantity=units,
                                  order_type="LIMIT", price=price, paper_price=reference or price)

    def test_weighted_execution_and_partial_exit(self):
        self.fill("BUY", 2, 110, 100)
        self.fill("BUY", 3, 105)
        self.fill("SELL", 1, 120)
        self.assertEqual(self.t.get_position_pnl(" reliance ", prices={"reliance": 102}), -4)
        self.assertEqual(self.t.get_live_pnl(prices={"RELIANCE": 105}), 8)
        self.read.assert_not_called()

    def test_reversal_and_full_exit(self):
        self.fill("BUY", 2, 100)
        self.fill("SELL", 5, 110)
        self.assertEqual(self.t.get_live_pnl(prices={"RELIANCE": 100}), 30)
        self.fill("BUY", 3, 101)
        self.assertEqual(self.t.get_live_pnl(), 0)
        self.assertEqual(self.t.get_position_pnl("RELIANCE"), 0)

    def test_delayed_fill_uses_execution_sequence(self):
        pending = self.fill("BUY", 5, 90, 100)
        self.assertEqual(self.t.get_live_pnl(), 0)
        self.fill("SELL", 2, 110)
        self.t.modify_order(pending, price=101, paper_price=100)
        self.assertEqual(self.t.get_live_pnl(prices={"RELIANCE": 105}), 15)

    def test_cache_age_and_updates(self):
        self.fill("BUY", 2, 100)
        router = self.t._stream.ticks
        router.socket = Mock(connected=True)
        router.tokens["RELIANCE"] = "token"
        for mark in (102, 97):
            router.latest["token"] = monotonic(), {"ltp": mark}
            self.assertEqual(self.t.get_live_pnl(), (mark - 100) * 2)
        router.latest["token"] = monotonic() - 10, {"ltp": 102}
        with self.assertRaises(MarketDataUnavailableError):
            self.t.get_live_pnl()
        self.assertEqual(self.t.get_live_pnl(max_age_seconds=30), 4)

    def test_paper_derivative_units_and_no_partial_result(self):
        self.fill("BUY", 5, 100)
        self.t.place_order(CALL, exchange="NFO", transaction_type="SELL", quantity=65,
                           price=50, order_type="LIMIT", paper_price=50)
        with self.assertRaises(ValidationError):
            self.t.get_live_pnl(prices={"RELIANCE": 101})
        self.assertEqual(self.t.get_live_pnl(exchange="NFO", prices={CALL: 51}), -65)
        self.assertEqual(self.t.get_live_pnl(prices={CALL: 51, "RELIANCE": 101}), -60)

    def test_live_snapshot_and_mode_isolation(self):
        option = dict(exchange_code="NFO", stock_code="NIFTY", product_type="Options", quantity="65",
                      action="Sell", average_price="100", expiry_date="2026-12-29", right="Call",
                      strike_price="25000")
        self.read.return_value["data"].append(option)
        marks = {"RELIANCE": 102, CALL: 90}
        self.assertEqual(self.t.get_live_pnl(mode="LIVE", prices=marks), 660)
        self.read.assert_called_once()
        self.assertEqual(self.t.get_live_pnl(), 0)
        self.t.set_trading_mode("LIVE", confirm_live=True)
        self.assertEqual(self.t.get_position_pnl(CALL, prices={CALL: 101}), -65)
        self.assertEqual(self.t.get_live_pnl(mode="PAPER"), 0)

    def test_missing_basis(self):
        for value in (None, "NaN", 0, -1, True):
            self.cash["average_price"] = value
            with self.assertRaises(InvalidResponseError):
                self.t.get_live_pnl(mode="LIVE", prices={"RELIANCE": 101})

    def test_reject_bad_inputs_before_broker_read(self):
        for args in (dict(prices={"A": 0}), dict(prices={"a": 1, "A": 2}), dict(exchange="X"),
                     dict(max_age_seconds=True), dict(max_age_seconds=-1), dict(max_age_seconds=float("nan"))):
            with self.assertRaises(ValidationError):
                self.t.get_live_pnl(mode="LIVE", **args)
        self.read.assert_not_called()
