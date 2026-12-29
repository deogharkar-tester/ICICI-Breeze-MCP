from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from breezex import BacktestEngine, ValidationError
from tests.test_backtest_strategy import candles


class ReplayTests(TestCase):
    def setUp(self):
        self.bt = BacktestEngine()
        self.bt.prepare_backtest_data(candles(), warmup_bars=3)

    def test_manual_clock_and_isolation(self):
        replay = self.bt.replay_candles()
        self.assertEqual(replay.status, "READY")
        self.assertIsNone(replay.current_candle)
        self.assertIsNone(replay.previous_candle)
        self.assertIsNone(replay.current_time)
        self.assertTrue(replay.history().empty)
        first = replay.step()
        self.assertTrue(replay.new_session)
        self.assertEqual(replay.current_time, pd.Timestamp("2026-01-05 09:16"))
        self.assertTrue(first.is_warmup)
        self.assertEqual(first.attrs, {})
        first["close"] = 900
        replay.step()
        self.assertFalse(replay.new_session)
        self.assertEqual(replay.previous_candle.close, 4)
        seen = replay.history()
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen.attrs, {})
        seen.loc[1, "close"] = 999
        self.assertEqual(replay.current_candle.close, 3)
        self.assertFalse(replay.session_closed)

    def test_pause_resume_and_exhaustion(self):
        replay = self.bt.replay_candles(speed=4)
        with patch("breezex.backtesting.replay.sleep") as wait:
            next(replay)
            wait.assert_not_called()
            next(replay)
            wait.assert_called_once_with(0.25)
            replay.pause()
            self.assertEqual(list(replay), [])
            self.assertEqual(replay.step().name, 2)
            self.assertEqual(replay.status, "PAUSED")
            replay.set_speed(0)
            self.assertEqual([row.name for row in replay.resume()], list(range(3, 9)))
            wait.assert_called_once()
        self.assertEqual(replay.status, "FINISHED")
        self.assertIsNone(replay.step())
        self.assertEqual(len(replay.history()), 9)
        replay.reset()
        self.assertEqual(replay.status, "READY")
        self.assertIsNone(replay.current_time)
        self.assertEqual(replay.step().name, 0)

    def test_batch_and_replay_match(self):
        self.bt.register_strategy("EMA_CROSSOVER", fast_ema=2, slow_ema=3)
        expected = self.bt.run_backtest()
        replay = self.bt.replay_candles()
        self.bt.set_entry_conditions(("close", ">", 1))
        self.bt.prepare_backtest_data(candles().iloc[:4])
        for i, row in enumerate(replay):
            self.assertEqual(row.candle_end, replay.current_time)
            pd.testing.assert_frame_equal(replay.history(), expected.iloc[:i+1])
        self.assertEqual(self.bt.cash, 100000)

    def test_lazy_callback_and_rewind(self):
        seen = []
        def strategy(history):
            seen.append(len(history))
            self.assertFalse(history.attrs)
            self.assertNotIn("SIGNAL", history)
            return "BUY" if history.close.iloc[-1] > 2 else "HOLD"
        self.bt.register_strategy("custom", strategy, indicators={"ema": [2]})
        replay = self.bt.replay_candles()
        for _ in range(3):
            self.assertTrue(pd.isna(replay.step().SIGNAL))
        self.assertEqual(seen, [])
        self.assertEqual(replay.step().SIGNAL, "HOLD")
        self.assertEqual(seen, [4])
        list(replay)
        self.assertEqual(seen, list(range(4, 10)))
        pd.testing.assert_frame_equal(replay.history(), self.bt.run_backtest())
        replay.reset()
        self.assertTrue(replay.history().empty)
        self.assertTrue(pd.isna(replay.step().SIGNAL))

    def test_callback_failure_keeps_cursor(self):
        self.bt.register_strategy("invalid", lambda history: "oops")
        replay = self.bt.replay_candles()
        for _ in range(3):
            replay.step()
        with self.assertRaises(ValidationError):
            replay.step()
        self.assertEqual(len(replay.history()), 3)
        self.assertEqual(replay.current_candle.name, 2)

    def test_sessions_and_gaps(self):
        data = candles().iloc[:3].copy()
        data["timestamp"] = pd.to_datetime(["2026-01-23 15:15", "2026-01-27 09:15", "2026-01-27 11:15"])
        self.bt.prepare_backtest_data(data, 60, strict=False)
        replay = self.bt.replay_candles()
        replay.step()
        self.assertTrue(replay.session_closed)
        self.assertEqual(replay.current_time, pd.Timestamp("2026-01-23 15:30"))
        replay.step()
        self.assertTrue(replay.new_session)
        self.assertFalse(replay.session_closed)
        self.assertEqual(replay.previous_candle.close, 4)
        replay.step()
        self.assertFalse(replay.new_session)
        self.assertEqual(replay.current_time, pd.Timestamp("2026-01-27 12:15"))
        self.assertFalse(replay.session_closed)

    def test_nfo_expiry_and_daily(self):
        data = candles().iloc[:1].assign(timestamp=pd.Timestamp("2026-12-22"))
        with patch("breezex.trading_calendar._now", return_value=pd.Timestamp(
                "2026-12-23", tz="Asia/Kolkata")):
            for expiry, minute in [(None, 45), ("2026-12-22", 30)]:
                self.bt.prepare_backtest_data(data, "DAY", exchange="NFO", index_expiry=expiry)
                replay = self.bt.replay_candles()
                replay.step()
                self.assertTrue(replay.session_closed)
                self.assertEqual(replay.current_time.minute, minute)

    def test_validation(self):
        with self.assertRaises(ValidationError):
            BacktestEngine().replay_candles()
        for speed in (True, -1, float("inf"), float("nan"), "fast"):
            with self.assertRaises(ValidationError):
                self.bt.replay_candles(speed=speed)
