from unittest import TestCase
from unittest.mock import Mock, patch

from breezex import StrategyEngine, ValidationError
from breezex import trading_calendar as cal
from .test_strategy_live_signals import candles


class TimeframeExecutionTests(TestCase):
    def setUp(self):
        self.engine = StrategyEngine(timeframe=1)
        self.engine.create_strategy("trend", "NIFTY", exchange="INDEX")
        self.engine.set_signal_rules("trend", timeframes={2: {"sma": [2]}},
                                     entry=("close", ">", "TF2_SMA_2"))
        self.data = candles([98, 100, 102, 104, 101, 200])
        for key in ("open", "high", "low"):
            self.data[key] = self.data.close

    def preview(self, minute):
        return self.engine.evaluate_signal("trend", self.data, at=f"2026-01-27T09:{minute}:00")

    def test_boundaries(self):
        self.assertEqual(self.preview(18)["reason"], "WARMUP")
        self.assertEqual(self.preview(19)["signal"], "BUY")
        self.assertEqual(self.preview(20)["values"]["TF2_SMA_2"], 102)
        self.assertEqual(self.preview(21)["values"]["TF2_SMA_2"], 152)

    def test_crossover_uses_previous_completed_value(self):
        self.engine.set_signal_rules("trend", timeframes={2: {"sma": [2]}},
                                     entry=("close", "crossover", "TF2_SMA_2"))
        self.data.loc[4, ["open", "high", "low", "close"]] = 110
        self.assertEqual(self.preview(21)["signal"], "HOLD")

    def test_partial_resets_history(self):
        self.data.loc[2, "is_partial"] = True
        self.assertEqual(self.preview(21)["reason"], "WARMUP")

    def test_missing_price_breaks_confirmation(self):
        self.data.loc[4, "high"] = float("nan")
        self.assertEqual(self.preview(20)["reason"], "INCOMPLETE")
        self.assertEqual(self.preview(21)["reason"], "WARMUP")

    def test_missing_minute(self):
        self.data = self.data.drop(1)
        self.assertEqual(self.preview(20)["reason"], "WARMUP")
        self.assertEqual(self.preview(21)["signal"], "BUY")

    def test_invalid_changes_are_atomic(self):
        before = self.engine.get_signal_rules("trend")
        for frames in ({}, {1: {}}, {"DAY": {}}, {2: {}, "2minute": {}}, {2: {"bad": True}}):
            with self.assertRaises(ValidationError):
                self.engine.set_signal_rules("trend", timeframes=frames, entry=("close", ">", 1))
        with self.assertRaises(ValidationError):
            self.engine.update_strategy("trend", timeframe=3)
        self.assertEqual(before, self.engine.get_signal_rules("trend"))
        self.assertEqual(self.preview(19)["signal"], "BUY")

    def test_tick_and_close_share_closed_confirmation(self):
        self.engine.create_strategy("tick", "NIFTY", trigger="TICK")
        self.engine.set_signal_rules("tick", **self.engine.get_signal_rules("trend"))
        self.engine.start()
        client = Mock()
        now = cal._local("2026-01-27T09:20:05")
        client.get_live_freshness.return_value = {"NIFTY": {"is_fresh": True}}
        client.get_cached_tick.return_value = dict(ltp=200, last_trade_time=now)
        self.data.loc[5, "is_closed"] = False
        client.get_live_candles.side_effect = lambda *a, completed_only: (
            self.data.iloc[:-1] if completed_only else self.data)
        with patch.object(cal, "_now", return_value=now):
            events = self.engine.run_signal_cycle(client, lambda event: event)
            self.assertFalse(self.engine.run_signal_cycle(client, lambda event: event))
        self.assertEqual(events["tick"]["signal"], "BUY")
        self.assertEqual(events["trend"]["signal"], "HOLD")
        for event in events.values():
            self.assertEqual(event["values"]["TF2_SMA_2"], 102)
            self.assertEqual(event["timeframe_ends"][2].minute, 19)
        client.place_order.assert_not_called()
