from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, MarketDataUnavailableError, ValidationError, api
from breezex.trading_calendar import IST
from checks._fixtures import fixture


class ProfitTests(TestCase):
    def setUp(self):
        self.root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.clock = self.enterContext(patch("breezex.trading_calendar._now",
                                            return_value=datetime(2026, 12, 28, 10, tzinfo=IST)))
        self.enterContext(patch.object(api, "fetch", side_effect=AssertionError("Network")))
        self.submit = self.enterContext(patch("breezex.placement.submit", return_value="ORDER1"))
        self.t = self.new()

    def new(self, path=None):
        return BreezeX(api_key="a", api_secret="b", session_token="c",
                       instrument_dir=self.root, capital_db=path)

    def buy(self, qty=5, price=100, live=False):
        return self.t.place_order("RELIANCE", exchange="NSE", transaction_type="BUY", quantity=qty,
                                  order_type="LIMIT", price=price, confirm_live=live,
                                  paper_price=None if live else 100)

    def test_disabled_invalid_and_precision(self):
        self.assertIsNone(self.t.check_max_profit()["max_profit"])
        for bad in (0, False, None, -1, 0.001, "NaN", "inf"):
            with self.assertRaises(ValidationError):
                self.t.set_max_profit(bad)
        with self.assertRaises(ValidationError):
            self.t.set_max_profit(10, mode="other")
        self.assertEqual(self.t.set_max_profit("10.05"), 10.05)
        self.assertEqual(self.t.check_max_profit()["max_profit"], 10.05)

    def test_exact_target_blocks_entry_and_modify_but_allows_cancel_and_exit(self):
        self.t.set_max_profit(10)
        pending = self.buy(1, 90)
        self.buy()
        with patch.object(self.t, "get_cached_ltp_data", return_value={"RELIANCE": 102}):
            with self.assertRaisesRegex(ValidationError, "Daily maximum profit"):
                self.buy(2)
        self.t.set_max_profit(500)
        with self.assertRaisesRegex(ValidationError, "Daily maximum profit"):
            self.t.modify_order(pending, price=95, paper_price=100)
        self.t.cancel_order(pending)
        self.t.exit_position("RELIANCE", price=99, paper_price=99)
        self.assertEqual(self.t.get_net_quantity("RELIANCE"), 0)
        self.assertEqual(self.t.check_max_profit()["reason"], "profit")

    def test_partial_and_combined(self):
        self.t.set_max_profit(10)
        self.t.set_max_loss(5)
        self.buy()
        self.t.exit_position("RELIANCE", quantity=2, price=102, paper_price=102)
        with patch.object(self.t, "get_cached_ltp_data", return_value={"RELIANCE": 102}) as marks:
            status = self.t.check_max_profit()
            marks.assert_called_once()
        self.assertEqual((status["pnl"], status["reason"], status["blocked"]), (10, "profit", True))
        self.assertTrue(self.t.check_max_loss()["blocked"])

    def test_below_target_and_missing_prices(self):
        self.t.set_max_profit(10)
        self.buy()
        with self.assertRaises(MarketDataUnavailableError):
            self.buy(1)
        with patch.object(self.t, "get_cached_ltp_data", return_value={"RELIANCE": 101.9}):
            self.assertFalse(self.t.check_max_profit()["blocked"])
            self.buy(1)

    def test_realized_profit_rollover(self):
        self.t.set_max_profit(9)
        self.buy()
        self.t.exit_position("RELIANCE", price=102, paper_price=102)
        self.assertTrue(self.t.check_max_profit()["blocked"])
        self.clock.return_value += timedelta(days=1)
        status = self.t.check_max_profit()
        self.assertEqual((status["blocked"], status["max_profit"], status["pnl"]), (False, 9, 0))

    def test_persistence_and_mode_isolation(self):
        path = Path(self.root) / "ledger.db"
        self.t = self.new(path)
        self.t.set_max_profit(10)
        self.t.set_max_loss(5)
        self.buy()
        self.t.exit_position("RELIANCE", price=102, paper_price=102)
        self.assertTrue(self.t.check_max_profit()["blocked"])
        other = self.new(path)
        status = other.check_max_profit()
        self.assertEqual((status["max_profit"], status["max_loss"], status["reason"]), (10, 5, "profit"))
        self.assertIsNone(other.check_max_profit(mode="LIVE")["max_profit"])

    def test_live_both_limits_single_read_no_write(self):
        self.t.set_max_profit(10, mode="LIVE")
        self.t.set_max_loss(5, mode="LIVE")
        self.t.set_trading_mode("LIVE", confirm_live=True)
        self.t._session.token = "issued"
        with patch("breezex.loss_guard.live_realized", return_value=({("RELIANCE", "NSE"): 11}, {})) as read:
            with self.assertRaisesRegex(ValidationError, "Daily maximum profit"):
                self.buy(live=True)
            read.assert_called_once()
        self.submit.assert_not_called()

    def test_loss_still_locks(self):
        self.t.set_max_profit(10)
        self.t.set_max_loss(5)
        self.buy()
        self.t.exit_position("RELIANCE", price=99, paper_price=99)
        self.assertEqual(self.t.check_max_profit()["reason"], "loss")
        with self.assertRaisesRegex(ValidationError, "Daily maximum loss"):
            self.buy(1)
