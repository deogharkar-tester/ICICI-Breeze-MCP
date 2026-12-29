from unittest import TestCase

import pandas as pd

from breezex import BacktestEngine, ValidationError
from .test_backtest_strategy import candles
from .test_backtest_multileg import legs
from .test_backtest_reports import setup_engine


def threshold(history, level, exit_price=110):
    last = history.close.iloc[-1]
    if last == exit_price:
        return "SELL"
    return "BUY" if last == level else "HOLD"


def engine():
    bt = setup_engine(brokerage=1)
    bt.register_strategy("levels", threshold, level=100)
    return bt


class OptimizationTests(TestCase):
    def test_callback_and_isolation(self):
        bt = engine()
        original = bt.run_backtest(execute_orders=True)
        answer = bt.optimize_strategy({"level": [100, 99, 101]}, quantity=10)
        self.assertEqual(answer["best_params"], {"level": 99})
        self.assertEqual(answer["best_score"], answer["best_metrics"]["return_pct"])
        self.assertEqual(answer["trials"].status.tolist(), ["RANKED", "RANKED", "MIN_TRADES"])
        self.assertEqual(answer["best_result"].NET_PNL.iloc[-1], 78)
        pd.testing.assert_frame_equal(original, bt.run_backtest(execute_orders=True))

    def test_preset_preserves_fixed_period(self):
        bt = BacktestEngine()
        bt.prepare_backtest_data(candles())
        bt.set_trading_session(settle_at_end=True)
        bt.register_strategy("EMA_CROSSOVER", fast_ema=2, slow_ema=3)
        answer = bt.grid_search({"fast_ema": range(2, 5)}, constraint=lambda p: p["fast_ema"] < 3)
        self.assertEqual(answer["trials"].status.tolist(), ["RANKED", "FILTERED", "FILTERED"])
        pd.testing.assert_frame_equal(answer["best_result"], bt.run_backtest(execute_orders=True))

    def test_minimize_and_reverse(self):
        bt = engine()
        grid = {"level": [100, 99]}
        low = bt.grid_search(grid, objective="max_drawdown")
        high = bt.grid_search(grid, objective="max_drawdown", maximize=True)
        self.assertLess(low["best_score"], high["best_score"])
        self.assertFalse(low["maximize"])

    def test_tie_preserves_order(self):
        answer = engine().grid_search({"level": [101, 102]}, min_trades=0)
        self.assertEqual(answer["best_params"], {"level": 101})
        self.assertEqual(answer["trials"].trial.tolist(), [1, 2])

    def test_undefined(self):
        answer = engine().grid_search({"level": [99]}, objective="profit_factor")
        self.assertEqual(answer["trials"].status.tolist(), ["UNDEFINED"])
        self.assertIsNone(answer["best_result"])

    def test_filtered(self):
        answer = engine().grid_search({"level": [99]}, constraint=lambda p: False)
        self.assertIsNone(answer["best_params"])
        self.assertEqual(answer["trials"].status.tolist(), ["FILTERED"])

    def test_configure_rules(self):
        bt = setup_engine()
        def setup(trial, params):
            trial.set_entry_conditions(("close", "==", params["level"]))
            trial.set_trading_session(settle_at_end=True)
            trial.set_position_sizing(quantity=params["units"])
        answer = bt.grid_search({"level": [99, 100], "units": [1, 10]}, configure=setup)
        self.assertEqual(answer["best_params"], dict(level=99, units=10))
        self.assertEqual(answer["best_metrics"]["net_pnl"], 80)
        self.assertFalse(bt.get_trading_session()["settle_at_end"])
        self.assertEqual(bt.get_position_sizing()["units"], 1)

    def test_multileg(self):
        bt = BacktestEngine(mode="POSITIONAL")
        bt.register_strategy("legs", threshold, level=9)
        answer = bt.grid_search({"level": [9, 40]}, multileg=dict(
            legs=legs(), symbol="DEMO", expiry="2026-01-27", lot_size=25))
        self.assertEqual(answer["best_metrics"]["closed_trades"], 1)
        self.assertEqual(answer["best_metrics"]["net_pnl"], 50)

    def test_invalid(self):
        bt = engine()
        for grid in ({}, {"x": []}, {"x": "abc"}, {"!": [1]}, {"x": range(1001)}):
            with self.subTest(grid=grid), self.assertRaises(ValidationError):
                bt.grid_search(grid)
        for options in (dict(min_trades=True), dict(maximize=1), dict(objective="bad"),
                        dict(max_runs=0), dict(constraint=lambda p: 1)):
            with self.assertRaises(ValidationError):
                bt.grid_search({"level": [99]}, **options)

    def test_hook_error(self):
        bt = engine()
        def broken(trial, params):
            trial.configure_backtest(mode="SWING")
            raise RuntimeError("trial failed")
        with self.assertRaisesRegex(RuntimeError, "trial failed"):
            bt.grid_search({"level": [99]}, configure=broken)
        self.assertEqual(bt.get_backtest_config()["mode"], "POSITIONAL")
