from unittest import TestCase
from unittest.mock import Mock, patch

from breezex import StrategyEngine, ValidationError
from breezex import trading_calendar as cal
from .test_strategy_live_signals import candles


class WatchlistTests(TestCase):
    def setUp(self):
        self.now = cal._local("2026-01-27T09:17:05")
        clock = patch.object(cal, "_now", return_value=self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.bot = StrategyEngine(timeframe=1)
        self.bot.create_watchlist(" Banks ", [" a ", "B", "A"])
        self.bot.create_strategy("trend", "A")
        self.bot.set_signal_rules("trend", indicators={"sma": [2]}, entry=("close", ">", "SMA_2"))
        self.client = Mock()
        self.client.get_live_freshness.return_value = {"A": {"is_fresh": True}, "B": {"is_fresh": False}}
        self.client.get_live_candles.return_value = candles([100, 101])

    def scan(self):
        return self.bot.scan_watchlist("banks", "trend", self.client)

    def test_membership(self):
        self.assertEqual(self.bot.list_watchlists(), {"Banks": ("A", "B")})
        self.assertEqual(self.bot.add_to_watchlist("banks", ["b", "c"]), ("A", "B", "C"))
        self.assertEqual(self.bot.remove_from_watchlist("BANKS", "b"), ("A", "C"))
        self.assertEqual(self.bot.delete_watchlist("banks"), ("A", "C"))
        self.assertFalse(self.bot.list_watchlists())

    def test_atomic_errors(self):
        with self.assertRaises(ValidationError):
            self.bot.create_watchlist("BANKS", "C")
        with self.assertRaises(ValidationError):
            self.bot.remove_from_watchlist("banks", ["A", "C"])
        with self.assertRaises(ValidationError):
            self.bot.add_to_watchlist("banks", ["D", " "])
        self.assertEqual(self.bot.get_watchlist("banks"), ("A", "B"))

    def test_offline_isolation(self):
        bad = candles([100, 101])
        bad.attrs["trading_symbol"] = "C"
        self.bot.add_to_watchlist("banks", "C")
        results = self.bot.scan_watchlist("banks", "trend", candles={"A": bad, "b": candles([1, 2])})
        self.assertEqual(results["A"]["reason"], "INVALID_DATA")
        self.assertEqual(results["B"]["signal"], "BUY")
        self.assertEqual(results["B"]["symbol"], "B")
        self.assertEqual(results["C"]["reason"], "NO_DATA")
        self.assertEqual(self.bot.get_strategy("trend").symbol, "A")

    def test_live_snapshot_does_not_consume_callback(self):
        self.bot.start()
        results = self.scan()
        self.assertEqual(results["B"]["reason"], "STALE_FEED")
        self.assertEqual(results["A"]["signal"], "BUY")
        self.client.get_live_freshness.assert_called_once()
        self.client.get_live_candles.assert_called_once_with("A", 1, completed_only=True)
        self.assertEqual(self.bot.run_signal_cycle(self.client, lambda e: e["signal"]), {"trend": "BUY"})
        self.client.place_order.assert_not_called()

    def test_feed_aged_out(self):
        self.bot.start()
        self.client.get_live_freshness.return_value["A"]["exchange_time"] = self.now.replace(minute=15)
        self.assertEqual(self.scan()["A"]["reason"], "STALE_FEED")

    def test_tick(self):
        self.bot.update_strategy("trend", trigger="TICK")
        self.bot.start()
        bars = candles([100, 101, 103])
        bars.loc[2, "is_closed"] = False
        self.client.get_live_candles.return_value = bars
        tick = dict(ltp=103, last_trade_time=self.now)
        self.client.get_cached_tick.return_value = tick
        self.assertEqual(self.scan()["A"]["signal"], "BUY")
        self.client.get_cached_tick.side_effect = [tick, dict(tick, ltp=104)]
        self.assertEqual(self.scan()["A"]["reason"], "TICK_CHANGED")

    def test_lifecycle_guard(self):
        with self.assertRaises(ValidationError):
            self.scan()
        self.bot.start()
        def pause(*args, **kwargs):
            self.bot.pause()
            return candles([1, 2])
        self.client.get_live_candles.side_effect = pause
        with self.assertRaises(ValidationError):
            self.scan()

    def test_snapshot_membership(self):
        self.bot.start()
        def change(*args, **kwargs):
            self.bot.remove_from_watchlist("Banks", "B")
            return candles([1, 2])
        self.client.get_live_candles.side_effect = change
        self.assertEqual(list(self.scan()), ["A", "B"])
        self.assertEqual(self.bot.get_watchlist("Banks"), ("A",))

    def test_source_validation(self):
        for options in ({}, {"candles": []}, {"client": self.client, "candles": {}},
                        {"candles": {"A": None, "a": None}}):
            with self.assertRaises(ValidationError):
                self.bot.scan_watchlist("banks", "trend", **options)
