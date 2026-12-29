from decimal import Decimal
from random import getstate
from unittest import TestCase

import pandas as pd

from breezex import BacktestEngine, ValidationError
from .test_backtest_multileg import engine, simulate
from .test_backtest_walk_forward import engine as walk_engine, run, frame


def sample(changes=(4, -3, 2, -5), **kwargs):
    prices = [p for change in changes for p in (100, 100, 100 + change)]
    data = frame(prices)
    data["enter"] = [True, False, False] * len(changes)
    bt = BacktestEngine(**kwargs)
    bt.prepare_backtest_data(data)
    bt.set_entry_conditions("enter")
    bt.set_trading_session(max_holding_bars=2)
    return bt, bt.run_backtest(execute_orders=True)


class RobustnessTests(TestCase):
    def test_seed(self):
        bt, result = sample()
        state = getstate()
        a = bt.monte_carlo(result, simulations=40, seed=11)
        b = bt.monte_carlo(result, simulations=40, seed=11)
        self.assertEqual(state, getstate())
        pd.testing.assert_frame_equal(a["simulations"], b["simulations"])
        self.assertGreater(a["simulations"].net_pnl.nunique(), 1)
        self.assertEqual(a["percentiles"].loc[50, "net_pnl"], a["simulations"].net_pnl.median())

    def test_shuffle(self):
        bt, result = sample(brokerage=1)
        runs = bt.monte_carlo(result, method="shuffle", simulations=50, seed=0)["simulations"]
        self.assertEqual(set(runs.net_pnl), {result.NET_PNL.iloc[-1]})
        self.assertGreater(runs.max_drawdown.nunique(), 1)

    def test_circular_block(self):
        bt, result = sample()
        runs = bt.monte_carlo(result, simulations=10, block_size=4, seed=42)["simulations"]
        self.assertEqual(set(runs.net_pnl), {-2})

    def test_threshold(self):
        bt, result = sample([-10], initial_capital=100)
        mc = bt.monte_carlo(result, simulations=5, drawdown_limit_pct=10)
        self.assertEqual(mc["summary"]["probability_of_drawdown_pct"], 100)
        self.assertEqual(mc["summary"]["probability_of_loss_pct"], 100)
        self.assertEqual(mc["summary"]["probability_of_ruin_pct"], 0)

    def test_path_depletion(self):
        bt, result = sample([-60, 1], initial_capital=100)
        # The second entry is rejected, leaving one loss. Stress fees separately.
        self.assertEqual(bt.monte_carlo(result, simulations=1)["summary"]["closed_trades"], 1)
        bt, result = sample([-99], initial_capital=101, brokerage=1)
        self.assertEqual(bt.monte_carlo(result, simulations=1)["summary"]["probability_of_ruin_pct"], 100)

    def test_costs(self):
        bt, result = sample([10], brokerage=1, slippage=1)
        stress = bt.stress_test(result)
        self.assertEqual(stress.loc["baseline", "net_pnl"], Decimal("5.90"))
        self.assertEqual(stress.loc["higher_charges", "net_pnl"], Decimal("3.90"))
        self.assertEqual(stress.loc["higher_slippage", "net_pnl"], Decimal("3.80"))
        self.assertEqual(stress.loc["higher_costs", "net_pnl"], Decimal("1.80"))
        self.assertEqual(stress.loc["combined", "closed_trades"], 0)

    def test_missed(self):
        bt, result = sample()
        stress = bt.stress_test(result, remove_best=5)
        self.assertEqual(stress.loc["missed_winners", "closed_trades"], 2)
        self.assertEqual(stress.loc["missed_winners", "net_pnl"], -8)

    def test_basket(self):
        bt = engine(brokerage=1)
        result = simulate(bt)
        self.assertEqual(bt.monte_carlo(result, simulations=3)["summary"]["closed_trades"], 1)
        self.assertEqual(bt.stress_test(result).loc["higher_charges", "net_pnl"], 42)

    def test_walk_forward(self):
        bt = walk_engine()
        wf = run(bt)
        mc = bt.monte_carlo(wf, simulations=5)
        self.assertEqual(mc["baseline"]["net_pnl"], wf["summary"]["net_pnl"])
        self.assertEqual(mc["summary"]["closed_trades"], 3)
        wf["results"][2] = wf["results"][1]
        with self.assertRaises(ValidationError):
            bt.stress_test(wf)

    def test_unclosed(self):
        bt, _ = sample([10])
        bt.set_trading_session()
        with self.assertRaises(ValidationError):
            bt.monte_carlo(bt.run_backtest(execute_orders=True))

    def test_invalid(self):
        bt, result = sample()
        for options in [dict(seed=True), dict(simulations=0), dict(method="unknown"),
                        dict(block_size=5), dict(block_size=2, method="shuffle"), dict(drawdown_limit_pct=101)]:
            with self.subTest(**options), self.assertRaises(ValidationError):
                bt.monte_carlo(result, **options)
        for options in [dict(cost_multiplier=.5), dict(remove_best=-1)]:
            with self.assertRaises(ValidationError):
                bt.stress_test(result, **options)
