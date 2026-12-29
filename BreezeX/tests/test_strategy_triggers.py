from contextlib import redirect_stdout
from datetime import timedelta
from io import StringIO
from unittest import TestCase
from unittest.mock import Mock, patch

from breezex import StrategyEngine, ValidationError
from breezex import trading_calendar as cal
from checks.check_strategy_triggers import main
from .test_strategy_live_signals import candles


class TriggerTests(TestCase):
    def setUp(self):
        self.now = cal._local("2026-01-27T09:17:05")
        clock = patch.object(cal, "_now", side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.bot = StrategyEngine(timeframe=1)
        self.bot.create_strategy("fast", "NIFTY", trigger="TICK")
        self.bot.set_signal_rules("fast", indicators={"sma": [2]},
                                  entry=("close", ">", "SMA_2"), exit=("close", "<", "SMA_2"))
        self.bot.start()
        self.client = Mock()
        self.client.get_live_freshness.return_value = {"NIFTY": {"is_fresh": True}}
        self.tick(99)

    def tick(self, price, stamp=None):
        self.client.get_cached_tick.return_value = dict(ltp=price, last_trade_time=stamp or self.now)
        data = candles([100, 104, price])
        data.loc[2, "is_closed"] = False
        self.client.get_live_candles.return_value = data

    def run_cycle(self):
        return self.bot.run_signal_cycle(self.client, lambda event: event)

    def test_mock_socket(self):
        with redirect_stdout(StringIO()):
            main()

    def test_tick_identity(self):
        event = self.run_cycle()["fast"]
        self.assertFalse(event["is_closed"])
        self.assertEqual(event["signal"], "SELL")
        self.assertEqual(event["values"]["SMA_2"], 101.5)
        self.assertFalse(self.run_cycle())
        self.tick(110)
        self.assertEqual(self.run_cycle()["fast"]["signal"], "BUY")
        self.tick(99)
        self.assertFalse(self.run_cycle())
        self.tick(115, self.now - timedelta(seconds=1))
        self.assertFalse(self.run_cycle())
        self.now += timedelta(seconds=1)
        self.tick(110)
        self.assertIn("fast", self.run_cycle())
        self.client.place_order.assert_not_called()

    def test_stale_or_future(self):
        for offset in (-61, 1):
            self.tick(100, self.now + timedelta(seconds=offset))
            self.assertFalse(self.run_cycle())
        self.tick(100)
        self.client.get_live_freshness.return_value["NIFTY"]["is_fresh"] = False
        self.assertFalse(self.run_cycle())
        self.client.get_live_freshness.return_value["NIFTY"]["is_fresh"] = True
        self.assertTrue(self.run_cycle())

    def test_mixed_snapshot(self):
        tick = self.client.get_cached_tick.return_value
        self.client.get_cached_tick.side_effect = [tick, dict(tick, ltp=101)]
        self.assertFalse(self.run_cycle())
        self.client.get_cached_tick.side_effect = None
        self.assertTrue(self.run_cycle())

    def test_lifecycle_during_read(self):
        def pause(*args, **kwargs):
            self.bot.pause()
            return self.client.get_live_candles.return_value
        self.client.get_live_candles.side_effect = pause
        self.assertFalse(self.run_cycle())
        self.client.get_live_candles.side_effect = None
        self.bot.resume()
        self.assertTrue(self.run_cycle())
        self.bot.stop()
        self.bot.start()
        self.assertFalse(self.run_cycle())

    def test_loop_stop_and_cleanup(self):
        seen = []
        def finish(event):
            seen.append(event["ltp"])
            self.bot.stop_scheduler()
        self.bot.run_signal_loop(self.client, finish, poll_seconds=.01)
        self.assertEqual(seen, [99])
        self.assertFalse(self.run_cycle())

    def test_claim_before_failure(self):
        def fail(event):
            raise RuntimeError("failed")
        with self.assertRaisesRegex(RuntimeError, "failed"):
            self.bot.run_signal_loop(self.client, fail)
        self.assertFalse(self.run_cycle())

    def test_scheduled_tick(self):
        self.bot.stop()
        self.bot.schedule_strategy("fast", times="09:17")
        self.bot.start()
        self.client.get_cached_tick.return_value = None
        self.assertFalse(self.run_cycle())
        self.tick(100)
        self.assertTrue(self.run_cycle())
        self.tick(105)
        self.assertFalse(self.run_cycle())

    def test_closed_only(self):
        self.bot.stop()
        self.bot.update_strategy("fast", trigger="CANDLE_CLOSE")
        self.bot.start()
        event = self.run_cycle()["fast"]
        self.assertTrue(event["is_closed"])
        self.assertEqual(event["signal"], "BUY")
        self.assertFalse(self.run_cycle())
        self.now += timedelta(minutes=1)
        self.client.get_live_candles.return_value = candles([100, 104, 99])
        self.assertEqual(self.run_cycle()["fast"]["signal"], "SELL")
        self.client.get_cached_tick.assert_not_called()

    def test_blocked_entries(self):
        self.bot.pause()
        self.assertFalse(self.run_cycle())
        self.bot.resume()
        self.now = cal._local("2026-01-26T09:17")
        self.assertFalse(self.run_cycle())
        self.client.get_cached_tick.assert_not_called()
        with self.assertRaises(ValidationError):
            self.bot.run_signal_cycle(None, print)
