from unittest import TestCase

import pandas as pd

from breezex import BacktestEngine, ValidationError
from .test_backtest_multileg import legs


def frame(prices):
    return pd.DataFrame(dict(timestamp=pd.date_range("2026-01-05 09:15", periods=len(prices), freq="min"),
                             open=prices, high=prices, low=prices, close=prices))


def signal(history, level):
    return "BUY" if history.close.iloc[-1] == level else "HOLD"


def engine(prices=None, warmup=0):
    bt = BacktestEngine(mode="POSITIONAL", brokerage=1)
    bt.prepare_backtest_data(frame(prices or [10, 20, 12, 30] * 4), warmup_bars=warmup)
    bt.register_strategy("levels", signal, level=10)
    return bt


def run(bt, **options):
    defaults = dict(train_bars=4, test_bars=4, objective="net_pnl")
    return bt.walk_forward(dict(level=[10, 20]), **(defaults | options))


class WalkForwardTests(TestCase):
    def test_rolling(self):
        bt = engine()
        before = bt.run_backtest(execute_orders=True)
        wf = run(bt)
        self.assertEqual(wf["summary"]["net_pnl"], 48)
        self.assertEqual(wf["folds"].train_bars.tolist(), [4, 4, 4])
        self.assertEqual(wf["folds"].params.tolist(), [{"level": 20}] * 3)
        for result in wf["results"].values():
            self.assertEqual(result.EXIT_REASON.iloc[-1], "END_OF_BACKTEST")
            self.assertEqual(bt.get_backtest_report(result)["summary"]["net_pnl"], 16)
            self.assertEqual(result.BALANCE.iloc[0], 100000)
        pd.testing.assert_frame_equal(before, bt.run_backtest(execute_orders=True))

    def test_holdout_cannot_select(self):
        a = run(engine([10, 20, 12, 30, 10, 20, 12, 30]))
        b = run(engine([10, 20, 12, 30, 10, 20, 90, 10]))
        for key in ("params", "train_score"):
            self.assertEqual(a["folds"][key].tolist(), b["folds"][key].tolist())
        self.assertEqual(b["summary"]["net_pnl"], -82)

    def test_warmup_gap_stride(self):
        bt = engine(warmup=2)
        r = run(bt, gap_bars=1, step_bars=5)
        self.assertEqual(r["summary"]["tested_folds"], 2)
        self.assertEqual(r["folds"].test_start.iloc[0], bt.backtest_data.timestamp.iloc[7])
        for result in r["results"].values():
            self.assertEqual(len(result), 4)
            self.assertFalse(result.is_warmup.any())
            self.assertEqual(result.attrs["bars"], 4)
            self.assertEqual(result.POSITION_QTY.iloc[0], 0)

    def test_expanding(self):
        wf = run(engine(), expanding=True, step_bars=5)
        self.assertEqual(wf["folds"].train_bars.tolist(), [4, 9])
        self.assertEqual(wf["summary"]["unused_tail_bars"], 3)

    def test_no_winner(self):
        wf = run(engine(), min_trades=2)
        self.assertEqual(wf["summary"]["skipped_folds"], 3)
        self.assertIsNone(wf["summary"]["net_pnl"])
        self.assertFalse(wf["results"])

    def test_no_test_trades(self):
        wf = run(engine([10, 20, 12, 30, 11, 12, 13, 14]))
        self.assertEqual(wf["summary"]["tested_folds"], 1)
        self.assertEqual(wf["summary"]["net_pnl"], 0)

    def test_configure_sees_only_training(self):
        seen = []
        def configure(trial, params):
            seen.append(trial.backtest_data.timestamp.iloc[-1])
            trial.register_strategy("levels", signal, **params)
        bt = engine()
        wf = run(bt, configure=configure)
        self.assertEqual(seen, [bt.backtest_data.timestamp.iloc[i] for i in (3, 7, 11) for _ in range(2)])
        self.assertEqual(wf["summary"]["net_pnl"], 48)

    def test_basket(self):
        bt = BacktestEngine(mode="POSITIONAL")
        bt.register_strategy("levels", signal, level=9)
        opts = dict(legs=legs(), symbol="DEMO", expiry="2026-01-27", lot_size=25)
        wf = bt.walk_forward(dict(level=[9, 13]), train_bars=2, test_bars=2, multileg=opts)
        self.assertEqual(wf["folds"].params.iloc[0], {"level": 9})
        self.assertIn("contracts", wf["results"][1].attrs)
        self.assertEqual(len(opts["legs"]["call"]["data"]), 4)

    def test_invalid(self):
        for kw in [dict(train_bars=0), dict(test_bars=True), dict(gap_bars=-1), dict(step_bars=3),
                   dict(warmup_bars=-1), dict(train_bars=14), dict(expanding=1)]:
            with self.subTest(**kw), self.assertRaises(ValidationError):
                run(engine(), **kw)

    def test_derivative_holdout(self):
        bt = engine()
        bt.prepare_derivative_data(frame([10, 20, 12, 30] * 2), symbol="DEMO", instrument="FUT",
                                   expiry="2026-01-27", lot_size=25)
        result = run(bt)["results"][1]
        self.assertEqual(result.attrs["contract"]["lot_size"], 25)
        self.assertEqual(result.NET_PNL.iloc[-1], 448)
        self.assertIn("Equity curve", bt.plot_backtest(result))

    def test_preserve_capital(self):
        with self.assertRaises(ValidationError):
            run(engine(), configure=lambda trial, params: trial.configure_backtest(initial_capital=10))
