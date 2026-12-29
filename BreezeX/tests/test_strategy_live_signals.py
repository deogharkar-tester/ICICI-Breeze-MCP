from contextlib import redirect_stdout
from io import StringIO
from unittest import TestCase
from unittest.mock import Mock, patch

import pandas as pd

from breezex import StrategyEngine, ValidationError
from breezex import trading_calendar as cal
from checks.check_strategy_live_signals import main


def candles(prices):
    times = pd.date_range("2026-01-27 09:15", periods=len(prices), freq="min")
    return pd.DataFrame(dict(timestamp=times, candle_end=times + pd.Timedelta(minutes=1),
                             close=prices, is_closed=True, is_partial=False))


class LiveSignalTests(TestCase):
    def setUp(self):
        self.bot = StrategyEngine(timeframe=1)
        self.bot.create_strategy("Demo", "NIFTY", exchange="INDEX")
        self.bot.set_signal_rules("Demo", indicators={"sma": [2]},
                                  entry=("close", ">", "SMA_2"), exit=("close", "<", "SMA_2"))
        self.client = Mock()
        self.client.get_live_freshness.return_value = {"NIFTY": {"is_fresh": True}}
        self.client.get_live_candles.return_value = candles([100, 104])

    def preview(self, data, stamp="09:17"):
        return self.bot.evaluate_signal("Demo", data, at="2026-01-27T"+stamp)

    def live(self, stamp="09:17"):
        with patch.object(cal, "_now", return_value=cal._local("2026-01-27T"+stamp)):
            return self.bot.get_live_signal("Demo", self.client)

    def test_synthetic_stream(self):
        with redirect_stdout(StringIO()):
            main()

    def test_sides(self):
        for prices, expected in [([100, 104], "BUY"), ([104, 100], "SELL"), ([100, 100], "HOLD")]:
            event = self.preview(candles(prices))
            self.assertEqual(event["signal"], expected)
            self.assertEqual(event["reason"], "EVALUATED")
        self.bot.set_signal_rules("Demo", entry=("close", ">", 0), exit=("close", "<", 200))
        self.assertEqual(self.preview(candles([100, 104]))["signal"], "CONFLICT")

    def test_future_and_open(self):
        data = candles([100, 104, 1])
        self.assertEqual(self.preview(data)["values"]["SMA_2"], 102)
        data.loc[2, "is_closed"] = False
        self.assertEqual(self.preview(data)["signal"], "BUY")
        self.assertEqual(self.preview(data, "09:18")["reason"], "INCOMPLETE")

    def test_missing_and_stale(self):
        self.assertEqual(self.preview(pd.DataFrame())["reason"], "NO_DATA")
        self.assertEqual(self.preview(candles([1]), "09:16")["reason"], "WARMUP")
        self.assertEqual(self.preview(candles([1, 2]), "09:18:01")["reason"], "STALE_CANDLE")
        self.bot.update_strategy("Demo", warmup_bars=2)
        self.assertEqual(self.preview(candles([1, 2]))["reason"], "WARMUP")
        self.assertEqual(self.preview(candles([1, 2, 3]), "09:18")["signal"], "BUY")

    def test_partial_or_gap(self):
        data = candles([1, 2, 3])
        data.loc[1, "is_partial"] = True
        self.assertEqual(self.preview(data)["reason"], "INCOMPLETE")
        self.assertEqual(self.preview(data, "09:18")["reason"], "WARMUP")
        self.assertEqual(self.preview(data.drop(index=1), "09:18")["reason"], "WARMUP")

    def test_invalid_candles(self):
        data = candles([1, 2])
        for change in [data.iloc[::-1], data.assign(is_closed="True"), data.drop(columns="candle_end")]:
            with self.assertRaises(ValidationError):
                self.preview(change)
        data.attrs["trading_symbol"] = "BANKNIFTY"
        with self.assertRaises(ValidationError):
            self.preview(data)

    def test_atomic_rules(self):
        before = self.bot.get_signal_rules("Demo")
        for opts in [dict(entry=("missing", ">", 1)), dict(indicators={"sma": [0]}, entry=("close", ">", 1)), {}]:
            with self.assertRaises(ValidationError):
                self.bot.set_signal_rules("Demo", **opts)
        self.assertEqual(self.bot.get_signal_rules("Demo"), before)
        before["indicators"].clear()
        self.assertEqual(self.preview(candles([1, 2]))["signal"], "BUY")
        self.bot.start()
        with self.assertRaises(ValidationError):
            self.bot.set_signal_rules("Demo", entry=("close", ">", 1))

    def test_feed_gate(self):
        self.assertEqual(self.live()["reason"], "INACTIVE")
        self.bot.start()
        self.assertEqual(self.live("08:00")["reason"], "BEFORE_OPEN")
        self.client.get_live_freshness.assert_not_called()
        self.client.get_live_freshness.return_value["NIFTY"]["is_fresh"] = False
        self.assertEqual(self.live()["reason"], "STALE_FEED")
        self.client.get_live_candles.assert_not_called()

    def test_read_only(self):
        self.bot.start()
        self.assertEqual(self.live()["signal"], "BUY")
        self.client.get_live_candles.assert_called_once_with("NIFTY", 1, completed_only=True)
        self.client.get_live_freshness.assert_called_once_with(["NIFTY"], max_age_seconds=60,
                                                              max_exchange_age_seconds=60)
        self.client.place_order.assert_not_called()

    def test_pause_during_read(self):
        self.bot.start()
        def pause(*args, **kwargs):
            self.bot.pause()
            return candles([1, 2])
        self.client.get_live_candles.side_effect = pause
        self.assertEqual(self.live()["reason"], "STATE_CHANGED")

    def test_crossover(self):
        self.bot.set_signal_rules("Demo", indicators={"ema": [2, 3]},
                                  entry=("EMA_2", "crossover", "EMA_3"))
        self.assertEqual(self.preview(candles([4, 3, 2, 1, 2, 3]), "09:21")["signal"], "BUY")

    def test_tick_mode(self):
        self.bot.update_strategy("Demo", trigger="TICK")
        self.bot.start()
        with self.assertRaises(ValidationError):
            self.live()
