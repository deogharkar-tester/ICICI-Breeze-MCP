from unittest import TestCase

import pandas as pd

from breezex import ValidationError
from checks.check_option_strategy_optimization import example


class OptionOptimizationTests(TestCase):
    def setUp(self):
        self.plan, self.engine, self.candles, self.settings = example()

    def search(self, grid, **kwargs):
        return self.plan.optimize(self.engine, self.candles, grid, **self.settings, **kwargs)

    def test_matches_direct_replay_and_baseline(self):
        baseline = self.plan.backtest(self.engine, self.candles, **self.settings)
        result = self.search({"target": [None, 75, 50]}, objective="net_pnl")
        self.assertEqual(result["trials"].net_pnl.tolist(), [71, 21, -29])
        self.assertEqual(result["best_params"], {"target": 50})
        direct = self.plan.backtest(self.engine, self.candles, **self.settings, **result["best_params"])
        pd.testing.assert_frame_equal(result["best_result"], direct)
        self.assertEqual(result["best_result"].attrs["trades"], direct.attrs["trades"])
        comparison = self.engine.compare_strategies({"base": baseline, "selected": direct})
        self.assertEqual(comparison.index.tolist(), ["selected", "base"])
        self.assertEqual(baseline.NET_PNL.iloc[-1], -29)

    def test_lots_and_input_isolation(self):
        original = self.candles["long_call"].copy()
        result = self.engine.optimize_option_strategy(self.plan, self.candles,
            {"lots_multiplier": [1, 2]}, target=50, objective="net_pnl", **self.settings)
        best = result["best_result"]
        self.assertEqual(best.attrs["lots_multiplier"], 2)
        self.assertEqual(best.short_call_qty.iloc[1], -50)
        self.assertEqual(best.net_premium.iloc[0], 10)
        self.assertEqual(result["best_score"], 146)
        self.assertEqual(self.plan.legs[0].lots, 1)
        pd.testing.assert_frame_equal(original, self.candles["long_call"])

    def test_parallel_ranking(self):
        grid = {"stop_loss": [20, 50], "target": [50, 75]}
        serial = self.search(grid, objective="max_drawdown")
        parallel = self.search(grid, objective="max_drawdown", workers=2)
        self.assertFalse(serial["maximize"])
        self.assertEqual(serial["best_params"], {"stop_loss": 20, "target": 50})
        pd.testing.assert_frame_equal(serial["trials"], parallel["trials"])

    def test_unranked_or_filtered(self):
        result = self.search({"target": [50, None]}, min_trades=2,
                             constraint=lambda p: p["target"] is not None)
        self.assertIsNone(result["best_result"])
        self.assertIsNone(result["best_params"])
        self.assertEqual(result["trials"].status.tolist(), ["MIN_TRADES", "FILTERED"])

    def test_insufficient_capital(self):
        result = self.search({"lots_multiplier": [1000]})
        self.assertIsNone(result["best_score"])
        self.assertEqual(result["trials"].closed_trades.iloc[0], 0)

    def test_validation(self):
        for grid, kwargs in (({}, {}), ({"strike": [110]}, {}), ({"lots_multiplier": [0]}, {}),
                             ({"target": [50]}, {"target": 10}), ({"target": [1, 2]}, {"max_runs": 1}),
                             ({"stop_loss": [-1]}, {})):
            with self.subTest(grid=grid), self.assertRaises(ValidationError):
                self.search(grid, **kwargs)
