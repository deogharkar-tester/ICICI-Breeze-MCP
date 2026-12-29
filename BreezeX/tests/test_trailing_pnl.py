from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, MarketDataUnavailableError, ValidationError, api
from breezex.trading_calendar import IST
from checks._fixtures import fixture


class TrailingTests(TestCase):
    def setUp(self):
        self.root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.clock = self.enterContext(patch("breezex.trading_calendar._now",
                                            return_value=datetime(2026, 12, 28, 10, tzinfo=IST)))
        self.enterContext(patch.object(api, "fetch", side_effect=AssertionError("Network")))
        self.submit = self.enterContext(patch("breezex.placement.submit"))
        self.t = self.new()

    def new(self, path=None):
        return BreezeX(api_key="a", api_secret="b", session_token="c",
                       instrument_dir=self.root, capital_db=path)

    def buy(self, qty=10, price=100, live=False):
        return self.t.place_order("RELIANCE", exchange="NSE", transaction_type="BUY", quantity=qty,
                                  order_type="LIMIT", price=price, confirm_live=live,
                                  paper_price=None if live else 100)

    def observe(self, price):
        with patch.object(self.t, "get_cached_ltp_data", return_value={"RELIANCE": price}):
            return self.t.check_trailing_pnl()

    def test_disabled_and_validation(self):
        self.assertIsNone(self.t.check_trailing_pnl()["trailing"])
        for values in ((0, 0, 1), (1, 1, 1), (1, -1, 1), (1, 0, False),
                       (10, 1, 0), (10, 1, 0.001), (10, 11, 1), ("NaN", 1, 1)):
            with self.assertRaises(ValidationError):
                self.t.set_trailing_pnl(*values)
        with self.assertRaises(ValidationError):
            self.t.set_trailing_pnl(10, 5, 1, mode="X")

    def test_steps_gap_and_retracement(self):
        self.t.set_trailing_pnl(30, 15, 5)
        self.buy()
        self.assertFalse(self.observe(102.99)["trailing"]["active"])
        for price, floor in [(103, 15), (103.49, 15), (103.50, 20), (105.12, 35), (104, 35)]:
            self.assertEqual(self.observe(price)["trailing"]["floor"], floor)
        state = self.observe(103.50)
        self.assertEqual(state["trailing"]["peak_pnl"], 51.2)
        self.assertEqual(state["reason"], "trailing")
        self.assertTrue(self.observe(110)["blocked"])
        with self.assertRaisesRegex(ValidationError, "Trailing"):
            self.buy(1)
        self.t.exit_position("RELIANCE", price=105, paper_price=105)
        self.assertEqual(self.t.get_net_quantity("RELIANCE"), 0)

    def test_pending_modify_and_cancel(self):
        self.t.set_trailing_pnl(30, 0, 5)
        oid = self.buy(1, 90)
        self.buy()
        self.observe(103)
        with patch.object(self.t, "get_cached_ltp_data", return_value={"RELIANCE": 100}):
            with self.assertRaisesRegex(ValidationError, "Trailing"):
                self.t.modify_order(oid, price=91, paper_price=100)
        self.t.cancel_order(oid)

    def test_stale_and_reconfigure(self):
        self.t.set_trailing_pnl(30, 15, 5)
        self.buy()
        self.observe(105)
        with self.assertRaises(MarketDataUnavailableError):
            self.t.check_trailing_pnl()
        with self.assertRaises(ValidationError):
            self.t.set_trailing_pnl(100, 0, 1)
        self.assertEqual(self.t.set_trailing_pnl(30, 15, 5)["floor"], 35)

    def test_shared_snapshot_and_partial_exit(self):
        self.t.set_max_profit(100)
        self.t.set_max_loss(50)
        self.t.set_trailing_pnl(30, 15, 5)
        self.buy()
        self.t.exit_position("RELIANCE", quantity=5, price=104, paper_price=104)
        with patch.object(self.t, "get_cached_ltp_data", return_value={"RELIANCE": 104}) as quotes:
            self.assertEqual(self.t.check_max_loss()["trailing"]["floor"], 25)
            quotes.assert_called_once()
        self.assertEqual(self.observe(101)["reason"], "trailing")

    def test_fixed_guards_precedence(self):
        self.t.set_trailing_pnl(30, 15, 5)
        self.t.set_max_loss(20)
        self.buy()
        self.observe(103)
        self.assertEqual(self.observe(97)["reason"], "loss")

    def test_sqlite_and_rollover(self):
        path = Path(self.root) / "ledger.db"
        self.t = self.new(path)
        self.t.set_trailing_pnl(30, 15, 5)
        self.buy()
        self.observe(105)
        other = self.new(path)
        self.assertEqual(other.set_trailing_pnl(30, 15, 5)["peak_pnl"], 50)
        self.observe(103)
        self.assertTrue(other.check_trailing_pnl()["blocked"])
        self.assertIsNone(other.check_trailing_pnl(mode="LIVE")["trailing"])
        self.clock.return_value += timedelta(days=1)
        state = other.check_trailing_pnl()
        self.assertFalse(state["blocked"])
        self.assertFalse(state["trailing"]["active"])
        self.assertEqual(state["trailing"]["activate_at"], 30)

    def test_live_preflight(self):
        self.t.set_trailing_pnl(30, 15, 5, mode="LIVE")
        self.t.set_trading_mode("LIVE", confirm_live=True)
        self.t._session.token = "issued"
        with patch("breezex.loss_guard.live_realized",
                   side_effect=[({("RELIANCE", "NSE"): 40}, {}), ({("RELIANCE", "NSE"): 20}, {})]):
            self.assertTrue(self.t.check_trailing_pnl()["trailing"]["active"])
            with self.assertRaisesRegex(ValidationError, "Trailing"):
                self.buy(live=True)
        self.submit.assert_not_called()
