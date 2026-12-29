from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from breezex import BreezeX, ValidationError, api
from breezex.exceptions import BatchCancellationError, InvalidResponseError
from breezex.trading_calendar import IST
from checks._fixtures import fixture


class SquareoffTests(TestCase):
    def setUp(self):
        self.root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.clock = self.enterContext(patch("breezex.trading_calendar._now",
                                            return_value=datetime(2026, 12, 28, 10, tzinfo=IST)))
        self.timer = self.enterContext(patch("breezex.squareoff.Timer", side_effect=lambda *a: Mock()))
        self.enterContext(patch.object(api, "fetch", side_effect=AssertionError("Network")))
        self.enterContext(patch("breezex.placement.HTTPSConnection", side_effect=AssertionError("Write")))
        self.t = self.new()

    def new(self, path=None):
        return BreezeX(api_key="a", api_secret="b", session_token="c",
                       instrument_dir=self.root, capital_db=path)

    def buy(self, qty=5, price=100):
        return self.t.place_order("RELIANCE", exchange="NSE", transaction_type="BUY", quantity=qty,
                                  order_type="LIMIT", price=price, paper_price=100)

    def test_cancel_exit_latch_reset(self):
        self.buy()
        pending = self.buy(2, 90)
        report = self.t.kill_switch(paper_prices={"RELIANCE": 99})
        self.assertTrue(report["verified_flat"])
        self.assertEqual(report["cancelled"], [pending])
        self.assertIn("RELIANCE", report["submitted"])
        with self.assertRaisesRegex(ValidationError, "Kill switch"):
            self.buy(3)
        with self.assertRaises(ValidationError):
            self.t.reset_kill_switch()
        self.t.reset_kill_switch(confirm=True)
        self.buy(3)

    def test_unfilled_exit(self):
        self.buy()
        report = self.t.kill_switch(prices={"RELIANCE": 105}, paper_prices={"RELIANCE": 100})
        self.assertEqual(report["status"], "review_required")
        self.assertEqual(report["remaining"][0]["net_quantity"], 5)
        self.assertEqual(report["pending"], list(report["submitted"].values()))
        self.t.cancel_order(report["pending"][0])
        self.t.exit_position("RELIANCE", price=99, paper_price=99)

    def test_missing_price(self):
        self.buy()
        report = self.t.kill_switch()
        self.assertFalse(report["verified_flat"])
        self.assertEqual(report["errors"]["RELIANCE"], "missing_limit_price")
        self.assertTrue(self.t.get_squareoff_status()["locked"])

    def test_timer_replacement_and_once(self):
        self.buy()
        self.t.set_auto_squareoff("14:30")
        old = self.timer.call_args.args[1]
        prices = {"RELIANCE": 102}
        due = self.t.set_auto_squareoff("15:15", paper_prices=prices)
        prices.clear()
        old()
        self.assertEqual(self.t.get_squareoff_status()["status"], "armed")
        self.clock.return_value = due
        fire = self.timer.call_args.args[1]
        fire()
        fire()
        self.assertTrue(self.t.get_squareoff_status()["verified_flat"])
        self.assertEqual(self.t.get_realized_pnl(), 10)

    def test_invalid_schedule(self):
        for value in ("9:10", "10:00", "15:30", "24:00", "12:65", None):
            with self.assertRaises(ValidationError):
                self.t.set_auto_squareoff(value)
        self.timer.assert_not_called()

    def test_cancel_mode_change_and_late(self):
        self.t.set_auto_squareoff()
        self.assertTrue(self.t.cancel_auto_squareoff())
        self.timer.call_args.args[1]()
        self.t.set_auto_squareoff()
        self.t.set_trading_mode("LIVE", confirm_live=True)
        self.timer.call_args.args[1]()
        self.assertEqual(self.t.get_squareoff_status()["status"], "cancelled")
        self.t.set_trading_mode("PAPER")
        self.clock.return_value = self.t.set_auto_squareoff() + timedelta(minutes=2)
        self.timer.call_args.args[1]()
        self.assertEqual(self.t.get_squareoff_status()["status"], "missed")
        self.assertTrue(self.t.get_squareoff_status()["locked"])

    def test_live_confirmation(self):
        self.t.set_trading_mode("LIVE", confirm_live=True)
        for method in (self.t.kill_switch, self.t.set_auto_squareoff):
            for args in ({}, {"prices": {}}, {"confirm_live": True},
                         {"confirm_live": True, "prices": {}, "paper_prices": {}}):
                with self.assertRaises(ValidationError):
                    method(**args)
        self.assertFalse(self.t.get_squareoff_status()["locked"])

    def test_persistent_lock(self):
        path = Path(self.root) / "limits.db"
        self.new(path).kill_switch()
        self.t = self.new(path)
        with self.assertRaisesRegex(ValidationError, "Kill switch"):
            self.buy()
        self.t.set_trading_mode("LIVE", confirm_live=True)
        self.assertFalse(self.t.get_squareoff_status()["locked"])

    def test_partial_cancellation(self):
        error = BatchCancellationError(["A"], "B", ["C"], InvalidResponseError("bad"))
        with patch.object(self.t, "cancel_all_orders", side_effect=error):
            result = self.t.kill_switch()
        self.assertFalse(result["verified_flat"])
        self.assertEqual(result["unattempted"], ["C"])
        self.assertEqual(result["cancelled"], ["A"])

    def test_live_missing_order_record(self):
        self.t.set_trading_mode("LIVE", confirm_live=True)
        with (patch.object(self.t, "cancel_all_orders", return_value=["A"]),
              patch.object(api, "positions", return_value={"data": []}),
              patch.object(api, "orders", return_value={"data": []})):
            result = self.t.kill_switch(prices={}, confirm_live=True)
        self.assertFalse(result["verified_flat"])
        self.assertEqual(result["errors"]["A"], "missing_order_record")
        with self.assertRaises(ValidationError):
            self.t.reset_kill_switch(confirm=True)

    def test_scheduled_live_exit_reconciled(self):
        self.t.set_trading_mode("LIVE", confirm_live=True)
        self.clock.return_value = self.t.set_auto_squareoff("15:15", prices={"RELIANCE": 99},
                                                            confirm_live=True)
        position = dict(stock_code="RELIND", exchange_code="NSE", product_type="Cash",
                        action="Buy", quantity="5")
        filled = dict(exchange_code="NSE", order_id="EXIT1", status="Executed", quantity="5")
        with (patch.object(api, "positions", side_effect=[{"data": [position]}] * 3 + [{"data": []}]),
              patch.object(api, "orders", side_effect=[{"data": []}, {"data": [filled]}, {"data": []}]),
              patch("breezex.placement.squareoff", return_value="EXIT1") as submit):
            self.timer.call_args.args[1]()
            submit.assert_called_once()
            order = submit.call_args.args[1]
            self.assertEqual((order.transaction_type, order.quantity, order.price), ("SELL", 5, 99))
        result = self.t.get_squareoff_status()
        self.assertEqual(result["submitted"], {"RELIANCE": "EXIT1"})
        self.assertTrue(result["verified_flat"])
        self.assertTrue(result["locked"])

    def test_lock_precedes_cancellations(self):
        def cancel(**kwargs):
            with self.assertRaisesRegex(ValidationError, "Kill switch"):
                self.buy()
            with self.assertRaises(ValidationError):
                self.t.set_trading_mode("LIVE", confirm_live=True)
            with self.assertRaises(ValidationError):
                self.t.reset_kill_switch(confirm=True)
            return []
        with patch.object(self.t, "cancel_all_orders", side_effect=cancel):
            self.assertTrue(self.t.kill_switch()["verified_flat"])
