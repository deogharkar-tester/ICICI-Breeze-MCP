from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from breezex import BacktestEngine, ValidationError


def candles():
    return pd.DataFrame({
        "timestamp": pd.date_range("2026-01-05 09:15", periods=9, freq="min"),
        "open": 3, "high": 6, "low": 1, "close": [4, 3, 2, 1, 2, 3, 4, 3, 2],
    })


class StrategyTests(TestCase):
    def setUp(self):
        self.bt = BacktestEngine(25000)
        self.bt.prepare_backtest_data(candles(), warmup_bars=3)

    def test_preset_and_repeat(self):
        self.bt.register_strategy("EMA_CROSSOVER", fast_ema=2, slow_ema=3)
        with patch("socket.socket.connect", side_effect=AssertionError("Network")):
            result = self.bt.run_backtest()
        self.assertEqual(result.SIGNAL.tolist(), [pd.NA]*3 + ["HOLD", "HOLD", "BUY", "HOLD", "HOLD", "SELL"])
        self.assertEqual(result.attrs["strategy"], "EMA_CROSSOVER")
        self.assertEqual(result.EMA_3.iloc[2], 3)
        self.assertEqual(self.bt.cash, 25000)
        self.assertNotIn("SIGNAL", self.bt.backtest_data)
        self.bt.reset_backtest()
        pd.testing.assert_frame_equal(result, self.bt.run_backtest())

    def test_rules_and_conflicts(self):
        self.bt.set_entry_conditions([("close", ">", 3), ("close", "<", 2)], logic="or")
        self.bt.set_exit_conditions({"AND": [("close", ">", 2), ("high", ">=", 6)]})
        result = self.bt.run_backtest()
        self.assertEqual(result.SIGNAL.tolist()[3:], ["BUY", "HOLD", "SELL", "CONFLICT", "SELL", "HOLD"])
        self.bt.set_exit_conditions(None)
        self.assertEqual(self.bt.run_backtest().SIGNAL.iloc[6], "BUY")

    def test_indicator_rules_are_snapshots(self):
        indicators = {"sma": [2, 3]}
        rules = [("SMA_2", "crossover", "SMA_3")]
        self.bt.register_strategy("averages", indicators=indicators)
        self.bt.set_entry_conditions(rules)
        indicators["sma"].clear()
        rules.clear()
        result = self.bt.run_backtest()
        self.assertEqual(result.index[result.SIGNAL == "BUY"].tolist(), [5])

    def test_callback_prefix_and_isolation(self):
        seen = []
        def decide(history, *, threshold):
            self.assertEqual(history.attrs, {})
            self.assertIn("EMA_2", history)
            seen.append(len(history))
            close = history.close.iloc[-1]
            history.loc[0, "close"] = 999
            return "buy" if close > threshold else None
        self.bt.register_strategy("custom", decide, indicators={"ema": [2]}, threshold=3)
        result = self.bt.run_backtest()
        self.assertEqual(seen, list(range(4, 10)))
        self.assertEqual(result.SIGNAL.dropna().tolist(), ["BUY"])
        self.assertEqual(result.close.iloc[0], 4)
        self.assertEqual(self.bt.backtest_data.close.iloc[0], 4)

    def test_future_edits_do_not_change_earlier_decisions(self):
        self.bt.register_strategy("EMA_CROSSOVER", fast_ema=2, slow_ema=3)
        before = self.bt.run_backtest()
        changed = candles()
        changed.loc[7:, "close"] = 6
        self.bt.prepare_backtest_data(changed, warmup_bars=3)
        after = self.bt.run_backtest()
        pd.testing.assert_frame_equal(before.iloc[:7], after.iloc[:7])
        self.assertNotEqual(before.SIGNAL.iloc[-1], after.SIGNAL.iloc[-1])

    def test_invalid_registration_preserves_active_strategy(self):
        self.bt.set_entry_conditions(("close", ">", 3))
        original = self.bt.run_backtest()
        for kwargs in (dict(fast_ema=0), dict(fast_ema=9, slow_ema=9),
                       dict(fast_ema=True), dict(unknown=1), dict(strategy=lambda: "BUY"),
                       dict(indicators={"invalid": True})):
            with self.assertRaises(ValidationError):
                self.bt.register_strategy("EMA_CROSSOVER", **kwargs)
        pd.testing.assert_frame_equal(original, self.bt.run_backtest())

    def test_invalid_rules_and_missing_inputs(self):
        empty = BacktestEngine()
        with self.assertRaises(ValidationError):
            empty.run_backtest()
        with self.assertRaises(ValidationError):
            self.bt.run_backtest()
        with self.assertRaises(ValidationError):
            self.bt.set_entry_conditions([])
        with self.assertRaises(ValidationError):
            self.bt.set_exit_conditions("flag", logic="xor")
        self.bt.set_entry_conditions(("unknown", ">", 3))
        with self.assertRaises(ValidationError):
            self.bt.run_backtest()
        self.bt.register_strategy("bad", lambda history: "INVALID")
        with self.assertRaises(ValidationError):
            self.bt.set_exit_conditions(("close", ">", 3))
        with self.assertRaises(ValidationError):
            self.bt.run_backtest()
