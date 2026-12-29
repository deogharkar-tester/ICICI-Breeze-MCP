from datetime import timedelta
from unittest import TestCase
from unittest.mock import Mock, patch

from breezex import StrategyEngine, ValidationError
from breezex import trading_calendar as cal
from .test_strategy_live_signals import candles


class ConfirmationTests(TestCase):
    def setUp(self):
        self.now = cal._local("2026-01-27T09:16:05")
        clock = patch.object(cal, "_now", side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.bot = StrategyEngine(timeframe=1)
        self.bot.create_strategy("trend", "NIFTY")
        self.bot.set_signal_rules("trend", entry=("close", ">", 100), exit=("close", "<", 100))
        self.bot.set_signal_confirmation("trend")
        self.client = Mock()
        self.client.get_live_freshness.return_value = {"NIFTY": {"is_fresh": True}}

    def step(self, minute, price=101, callback=lambda e: e):
        self.now = self.now.replace(minute=minute)
        data = candles([price])
        data["candle_end"] = self.now.replace(second=0, tzinfo=None)
        data["timestamp"] = data.candle_end - timedelta(minutes=1)
        self.client.get_live_candles.return_value = data
        return self.bot.run_signal_cycle(self.client, callback).get("trend")

    def state(self):
        return self.bot.get_signal_confirmation("trend")

    def test_duplicate_and_reversal(self):
        self.bot.start()
        self.assertIsNone(self.step(16))
        self.assertIsNone(self.step(16))
        self.assertEqual(self.state()["count"], 1)
        event = self.step(17)
        self.assertTrue(event["confirmed"])
        self.assertEqual(event["confirmation_count"], 2)
        self.assertIsNone(self.step(18))
        self.assertIsNone(self.step(19, 99))
        self.assertIsNone(self.step(20))
        self.assertIsNone(self.step(21))
        self.assertIsNone(self.step(22, 98))
        self.assertEqual(self.step(23, 99)["signal"], "SELL")

    def test_hold_and_gap(self):
        self.bot.start()
        for minute, price in [(16, 101), (17, 100), (18, 101), (20, 101)]:
            self.assertIsNone(self.step(minute, price))
        self.assertEqual(self.step(21)["signal"], "BUY")

    def test_conflict(self):
        self.bot.set_signal_rules("trend", entry=("close", ">", 100), exit=("close", ">", 105))
        self.bot.start()
        self.step(16)
        self.assertIsNone(self.step(17, 106))
        self.assertEqual(self.state()["count"], 0)

    def test_new_day(self):
        self.bot.start()
        self.step(16)
        self.step(17)
        self.now += timedelta(days=1)
        self.assertIsNone(self.step(16))
        self.assertEqual(self.step(17)["signal"], "BUY")

    def test_tick_price_changes(self):
        self.bot.update_strategy("trend", trigger="TICK")
        self.bot.start()
        for price, expected in [(101, False), (101, False), (102, True), (103, False)]:
            data = candles([100, price])
            data.loc[1, "is_closed"] = False
            self.client.get_live_candles.return_value = data
            self.client.get_cached_tick.return_value = dict(ltp=price, last_trade_time=self.now)
            self.assertEqual(bool(self.bot.run_signal_cycle(self.client, lambda e: e)), expected)

    def test_scheduled_slots(self):
        self.bot.schedule_strategy("trend", times=["09:16", "09:19"])
        self.bot.start()
        self.assertIsNone(self.step(16))
        self.assertIsNone(self.step(17))
        self.assertEqual(self.step(19)["signal"], "BUY")

    def test_pause_and_restart(self):
        self.bot.start()
        self.step(16)
        self.bot.pause()
        self.bot.resume()
        self.assertIsNone(self.step(17))
        self.assertIsNotNone(self.step(18))
        self.bot.stop()
        self.bot.start()
        self.assertIsNone(self.step(19))
        self.assertIsNone(self.step(20))

    def test_callback_failure(self):
        self.bot.start()
        self.step(16)
        with self.assertRaises(RuntimeError):
            self.step(17, callback=Mock(side_effect=RuntimeError))
        self.assertIsNone(self.step(17))
        self.assertIsNone(self.step(18))

    def test_optional_repeats(self):
        self.bot.set_signal_confirmation("trend", suppress_duplicates=False)
        self.bot.start()
        self.assertIsNone(self.step(16))
        self.assertIsNotNone(self.step(17))
        self.assertIsNotNone(self.step(18))

    def test_clear_and_validate(self):
        for options in [dict(observations=v) for v in (0, -1, True, 1.5)] + [dict(suppress_duplicates=1)]:
            with self.assertRaises(ValidationError):
                self.bot.set_signal_confirmation("trend", **options)
        self.bot.clear_signal_confirmation("trend")
        self.assertIsNone(self.state())
        self.bot.start()
        with self.assertRaises(ValidationError):
            self.bot.set_signal_confirmation("trend")
        self.assertEqual(self.step(16, 100)["signal"], "HOLD")

    def test_previews_and_independent_strategies(self):
        self.bot.create_strategy("other", "NIFTY")
        self.bot.set_signal_rules("other", entry=("close", ">", 100))
        self.bot.set_signal_confirmation("other", observations=1)
        self.bot.start()
        self.assertIsNone(self.step(16))
        self.assertEqual(self.bot.get_signal_confirmation("other")["last_emitted"], "BUY")
        self.assertEqual(self.bot.get_live_signal("trend", self.client)["signal"], "BUY")
        self.assertEqual(self.state()["count"], 1)
        self.assertIsNone(self.state()["last_emitted"])
