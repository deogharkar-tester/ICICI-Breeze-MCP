from datetime import timedelta
from unittest import TestCase
from unittest.mock import Mock, patch

from breezex import ValidationError, trading_calendar as cal
from checks.check_strategy_execution import simulation


class ProtectionTests(TestCase):
    def setUp(self):
        self.bot, self.client, self.step = self.enterContext(simulation())

    def enter(self, **rules):
        self.bot.set_auto_protection("trend", **rules)
        self.bot.start()
        self.assertEqual(self.step(0, 101)["execution"]["status"], "FILLED")

    def state(self):
        return self.bot.get_auto_protection("trend")

    def net(self):
        return self.client.get_net_quantity("RELIANCE", mode="PAPER")

    def test_stop_gap_and_reset(self):
        self.enter(stoploss=5, target=10)
        self.assertEqual(self.state()["stop_price"], 96)
        event = self.step(1, 93)
        self.assertEqual(event["reason"], "STOPLOSS")
        self.assertEqual(event["execution"]["fill_price"], 93)
        self.assertEqual(self.net(), 0)
        self.assertIsNone(self.state()["stop_price"])
        self.step(2, 104)
        self.assertEqual(self.state()["target_price"], 114)

    def test_target_between_closes(self):
        self.enter(target=3)
        event = self.step(0, 104)
        self.assertEqual(event["reason"], "TARGET")
        self.assertEqual(event["trigger"], "PROTECTION")
        self.assertIsNone(self.step(0, 104))
        self.assertEqual(self.net(), 0)

    def test_step_and_ratchet(self):
        self.enter(stoploss=3, trail_amount=5, step=2)
        self.assertEqual(self.state()["stop_price"], 98)
        self.step(0, 106)
        self.assertEqual(self.state()["stop_price"], 100)
        self.step(0, 102)
        self.assertEqual(self.state()["stop_price"], 100)
        self.assertEqual(self.step(0, 100)["reason"], "TRAILING_STOPLOSS")

    def test_schedule_and_confirmation_bypass(self):
        self.bot.schedule_strategy("trend", times=["10:00", "10:01"])
        self.bot.set_signal_confirmation("trend", observations=2)
        self.bot.set_auto_protection("trend", stoploss=3)
        self.bot.start()
        self.assertIsNone(self.step(0, 101))
        self.step(1, 102)
        self.assertEqual(self.step(2, 99)["reason"], "STOPLOSS")
        self.assertEqual(self.net(), 0)
        self.assertEqual(self.bot.get_signal_confirmation("trend")["count"], 0)

    def test_stale_quote(self):
        self.enter(target=3)
        self.step(0, 104, quote=dict(ltp=104, last_trade_time=cal._now()-timedelta(seconds=10)))
        self.assertEqual(self.net(), 2)
        self.assertEqual(self.state()["high_watermark"], 101)

    def test_normal_exit_clears_levels(self):
        self.enter(stoploss=10)
        self.assertEqual(self.step(1, 99)["reason"], "EVALUATED")
        self.assertIsNone(self.state()["entry_price"])
        self.assertEqual(self.net(), 0)

    def test_exit_denial_latches(self):
        self.enter(stoploss=3)
        with patch.object(self.client, "exit_position", side_effect=ValidationError("Denied")):
            self.assertEqual(self.step(0, 98)["execution"]["status"], "BLOCKED")
        self.assertEqual(self.state()["triggered"], "STOPLOSS")
        self.assertEqual(self.step(1, 103)["execution"]["status"], "FILLED")
        self.assertEqual(self.net(), 0)

    def test_manual_squareoff(self):
        self.enter(target=3)
        self.client.exit_position("RELIANCE", price=102, paper_price=102)
        self.assertIsNone(self.step(1, 104))
        self.assertIsNone(self.state()["entry_price"])
        self.assertIsNone(self.step(1, 104))
        self.assertEqual(self.net(), 0)

    def test_pending_order_blocks_exit(self):
        self.enter(stoploss=3)
        self.client.place_order("RELIANCE", exchange="NSE", transaction_type="SELL",
                                quantity=2, price=110, order_type="LIMIT", paper_price=101)
        self.assertEqual(self.step(0, 98)["execution"]["reason"], "PENDING_ORDER")
        self.assertEqual(self.net(), 2)

    def test_manual_change(self):
        self.enter(target=3)
        self.client.exit_position("RELIANCE", price=102, quantity=1, paper_price=102)
        self.assertEqual(self.step(0, 104)["execution"]["reason"], "POSITION_CHANGED")
        self.assertEqual(self.net(), 1)

    def test_pause(self):
        self.enter(target=3)
        self.bot.pause()
        self.assertIsNone(self.step(0, 104))
        self.assertEqual(self.net(), 2)
        self.bot.resume()
        self.assertEqual(self.step(0, 104)["reason"], "TARGET")

    def test_callback_failure(self):
        self.enter(target=3)
        with self.assertRaises(RuntimeError):
            self.step(1, 104, Mock(side_effect=RuntimeError))
        self.assertEqual(self.net(), 0)
        self.assertIsNone(self.step(1, 104))

    def test_invalid_config(self):
        for rule in ({}, dict(step=1), dict(target=-1), dict(stoploss=True),
                     dict(trail_amount=0), dict(stoploss=0.001), dict(target=float("nan"))):
            with self.assertRaises(ValidationError):
                self.bot.set_auto_protection("trend", **rule)
        self.bot.set_auto_protection("trend", target=1)
        self.bot.clear_auto_protection("trend")
        self.assertIsNone(self.state())
        self.enter(stoploss=5)
        with self.assertRaises(ValidationError):
            self.bot.clear_auto_protection("trend")
        self.bot.stop()
        with self.assertRaises(ValidationError):
            self.bot.set_auto_protection("trend", target=10)

    def test_impossible_stop(self):
        self.bot.set_auto_protection("trend", stoploss=101)
        self.bot.start()
        self.assertEqual(self.step(0, 101)["execution"]["reason"], "INVALID_STOP_DISTANCE")
        self.assertEqual(self.net(), 0)

    def test_mode_change(self):
        self.enter(target=3)
        self.client.set_trading_mode("LIVE", confirm_live=True)
        with self.assertRaises(ValidationError):
            self.step(0, 104)
        self.assertEqual(self.net(), 2)
