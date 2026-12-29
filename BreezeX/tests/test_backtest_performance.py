from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from breezex import ValidationError
from breezex.backtesting.performance import _return_metrics, _trade_metrics
from .test_backtest_reports import setup_engine
from .test_backtest_multileg import engine, simulate


class PerformanceTests(TestCase):
    def test_returns(self):
        m = _return_metrics([D("0.10"), D("-0.05")], 2, D(0))
        self.assertAlmostEqual(float(m["annualized_volatility_pct"]), 15)
        self.assertAlmostEqual(float(m["sharpe_ratio"]), 1 / 3)
        self.assertAlmostEqual(float(m["sortino_ratio"]), 1)
        self.assertIsNone(m["historical_var_95_pct"])

    def test_tail(self):
        r = [D("-0.2"), D("-0.1")] + [D(0)] * 28
        m = _return_metrics(r, 252, D(0))
        self.assertEqual(m["historical_var_95_pct"], 10)
        self.assertAlmostEqual(float(m["historical_cvar_95_pct"]), 50 / 3)

    def test_constant(self):
        m = _return_metrics([D(1) / 3] * 12, 252, D(0))
        self.assertIsNone(m["sharpe_ratio"])
        self.assertIsNone(m["sortino_ratio"])
        self.assertEqual(m["annualized_volatility_pct"], 0)

    def test_trades(self):
        m = _trade_metrics(list(map(D, [10, 20, 0, 5, -4, -6])))
        self.assertEqual(m["profit_factor"], D("3.5"))
        self.assertEqual(m["average_loss"], 5)
        self.assertAlmostEqual(float(m["payoff_ratio"]), 7 / 3)
        self.assertEqual(m["expectancy"], D(25) / 6)
        self.assertEqual(m["max_consecutive_wins"], 2)
        self.assertEqual(m["max_consecutive_losses"], 2)

    def test_open_position(self):
        bt = setup_engine()
        result = bt.run_backtest(execute_orders=True, quantity=10)
        r = bt.get_backtest_report(result, sessions_per_year=2)
        m = r["summary"]
        self.assertEqual(m["annualized_return_pct"], D("0.08"))
        self.assertEqual(m["recovery_factor"], 4)
        self.assertEqual(m["max_underwater_bars"], 1)
        self.assertEqual(m["current_underwater_bars"], 1)
        self.assertIsNone(m["expectancy"])
        self.assertEqual(list(r["daily"].return_pct), [0, D("0.08")])
        self.assertEqual(m, bt.get_performance_metrics(result, sessions_per_year=2))
        self.assertLess(bt.get_performance_metrics(result, sessions_per_year=2,
                                                   risk_free_pct=5)["sharpe_ratio"], 0)

    def test_basket(self):
        bt = engine(brokerage=1)
        m = bt.get_performance_metrics(simulate(bt))
        self.assertEqual(m["expectancy"], 46)
        self.assertEqual(m["max_consecutive_wins"], 1)
        self.assertIsNone(m["profit_factor"])
        self.assertIsNone(m["annualized_return_pct"])
        self.assertIsNone(m["sharpe_ratio"])

    def test_no_trades(self):
        bt = setup_engine()
        bt.set_entry_conditions(("close", ">", 200))
        m = bt.get_performance_metrics(bt.run_backtest(execute_orders=True))
        for key in ("calmar_ratio", "recovery_factor", "profit_factor", "sharpe_ratio", "sortino_ratio"):
            self.assertIsNone(m[key])
        self.assertEqual(m["max_underwater_bars"], 0)

    def test_validation(self):
        bt = setup_engine()
        result = bt.run_backtest(execute_orders=True)
        for options in (dict(sessions_per_year=0), dict(sessions_per_year=True),
                        dict(risk_free_pct=-1), dict(risk_free_pct="NaN")):
            with self.assertRaises(ValidationError):
                bt.get_performance_metrics(result, **options)

    def test_export(self):
        bt = setup_engine()
        with TemporaryDirectory() as folder:
            path = bt.export_backtest_report(bt.run_backtest(execute_orders=True),
                                             Path(folder) / "metrics.zip", risk_free_pct=5)
            with ZipFile(path) as z:
                self.assertIn(b"sortino_ratio", z.read("summary.csv"))
                self.assertIn(b"return_pct", z.read("daily.csv"))
                self.assertIn(b"underwater_bars", z.read("equity.csv"))
