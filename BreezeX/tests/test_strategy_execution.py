from datetime import timedelta
from unittest import TestCase
from unittest.mock import Mock, patch

from breezex import ValidationError, trading_calendar as cal
from .test_strategy_live_signals import candles
from checks.check_strategy_execution import simulation


class ExecutionTests(TestCase):
    def setUp(self):
        self.engine, self.client, self.step = self.enterContext(simulation())
        self.engine.start()

    def order(self, side, price, reference):
        return self.client.place_order("RELIANCE", exchange="NSE", transaction_type=side,
                                       quantity=2, price=price, paper_price=reference, order_type="LIMIT")

    def net(self):
        return self.client.get_net_quantity("RELIANCE", mode="PAPER")

    def test_round_trip(self):
        entry = self.step(0, 101)["execution"]
        self.assertEqual(entry["status"], "FILLED")
        self.assertEqual(self.net(), 2)
        self.assertEqual(self.engine.get_auto_execution("trend")["entry_order_id"], entry["order_id"])
        self.assertIsNone(self.step(0, 101))
        self.assertEqual(self.step(1, 102)["execution"]["reason"], "POSITION_EXISTS")
        exit_order = self.step(2, 99)["execution"]
        self.assertTrue(self.client.get_paper_order(exit_order["order_id"])["is_exit"])
        self.assertEqual(self.net(), 0)
        self.assertEqual(self.step(3, 98)["execution"]["reason"], "FLAT")
        self.assertIsNone(self.engine.get_auto_execution("trend")["entry_order_id"])

    def test_other_position(self):
        self.order("BUY", 101, 101)
        self.assertEqual(self.step(0, 99)["execution"]["reason"], "POSITION_CHANGED")
        self.assertEqual(self.net(), 2)

    def test_replaced_position(self):
        self.step(0, 101)
        self.order("SELL", 98, 98)
        self.order("BUY", 102, 102)
        self.assertEqual(self.step(1, 99)["execution"]["reason"], "POSITION_CHANGED")
        self.assertEqual(self.net(), 2)

    def test_pending(self):
        self.order("BUY", 98, 102)
        self.assertEqual(self.step(0, 101)["execution"]["reason"], "PENDING_ORDER")
        self.assertEqual(self.net(), 0)

    def test_stale_then_retry(self):
        self.engine.stop()
        self.engine.set_signal_confirmation("trend", observations=1)
        self.engine.start()
        self.assertEqual(self.step(0, 101, quote={})["execution"]["reason"], "STALE_QUOTE")
        self.assertEqual(self.step(1, 101)["execution"]["status"], "FILLED")

    def test_confirmation(self):
        self.engine.stop()
        self.engine.set_signal_confirmation("trend")
        self.engine.start()
        self.assertIsNone(self.step(0, 101))
        self.assertEqual(self.net(), 0)
        self.assertEqual(self.step(1, 102)["execution"]["status"], "FILLED")
        self.assertIsNone(self.step(2, 103))
        self.assertIsNone(self.step(3, 99))
        self.assertEqual(self.net(), 2)
        self.assertEqual(self.step(4, 98)["execution"]["status"], "FILLED")

    def test_callback_raises_after_fill(self):
        with self.assertRaises(RuntimeError):
            self.step(0, 101, Mock(side_effect=RuntimeError))
        self.assertEqual(self.net(), 2)
        self.assertIsNone(self.step(0, 101))
        self.assertEqual(self.step(1, 99)["execution"]["status"], "FILLED")

    def test_wrong_client_or_mode(self):
        with self.assertRaises(ValidationError):
            self.engine.run_signal_cycle(Mock(), print)
        self.client.set_trading_mode("LIVE", confirm_live=True)
        with patch.object(self.client, "place_order") as place, self.assertRaises(ValidationError):
            self.step(0, 101)
        place.assert_not_called()
        self.assertEqual(self.net(), 0)

    def test_guard_denial(self):
        with patch.object(self.client, "_entry_guard", side_effect=ValidationError("Kill switch active")):
            report = self.step(0, 101)["execution"]
        self.assertEqual(report["status"], "BLOCKED")
        self.assertEqual(self.net(), 0)

    def test_disarm(self):
        with self.assertRaises(ValidationError):
            self.engine.clear_auto_execution("trend")
        self.engine.stop()
        with self.assertRaises(ValidationError):
            self.engine.update_strategy("trend", symbol="NIFTYETF")
        self.engine.clear_auto_execution("trend")
        self.engine.start()
        self.assertNotIn("execution", self.step(0, 101))
        self.assertEqual(self.net(), 0)

    def test_pre_close_and_current_quote(self):
        now = cal._now()
        old = dict(ltp=101, last_trade_time=now - timedelta(seconds=2))
        self.assertEqual(self.step(0, 101, quote=old)["execution"]["reason"], "PRE_CLOSE_QUOTE")
        current = dict(ltp=103, last_trade_time=now + timedelta(minutes=1))
        self.assertEqual(self.step(1, 101, quote=current)["execution"]["fill_price"], 103)

    def test_tick_recheck(self):
        self.engine.stop()
        self.engine.clear_auto_execution("trend")
        self.engine.update_strategy("trend", trigger="TICK")
        self.engine.set_auto_execution("trend", self.client, quantity=2)
        self.engine.start()
        now = cal._now()
        data = candles([101])
        data["timestamp"] = now.replace(second=0, tzinfo=None)
        data["candle_end"] = data.timestamp + timedelta(minutes=1)
        data["is_closed"] = False
        self.client.get_live_candles.return_value = data
        tick = dict(ltp=101, last_trade_time=now)
        changed = dict(tick, ltp=102)
        self.client.get_cached_tick.side_effect = [tick, tick, changed, changed, changed, changed]
        def execute():
            return self.engine.run_signal_cycle(self.client, lambda e: e["execution"])["trend"]
        self.assertEqual(execute()["reason"], "TICK_CHANGED")
        self.assertEqual(self.net(), 0)
        data["close"] = 102
        self.assertEqual(execute()["status"], "FILLED")
        self.assertEqual(self.net(), 2)

    def test_configuration(self):
        self.engine.create_strategy("other", "RELIANCE")
        self.engine.set_signal_rules("other", entry=("close", ">", 100))
        with self.assertRaises(ValidationError):
            self.engine.set_auto_execution("other", self.client, quantity=1)
        self.engine.update_strategy("other", symbol="NIFTYETF")
        for bad in [True, 0, -1, 1.5]:
            with self.assertRaises(ValidationError):
                self.engine.set_auto_execution("other", self.client, quantity=bad)
        self.engine.update_strategy("other", exchange="INDEX", symbol="NIFTY")
        with self.assertRaises(ValidationError):
            self.engine.set_auto_execution("other", self.client, quantity=1)
