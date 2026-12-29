"""Cross-feature acceptance checks independent of broker credentials."""
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import pandas as pd

from breezex import BacktestEngine
from checks.check_backtest_optimization import example
from checks.check_backtest_portfolio import strategy


class Phase9Tests(TestCase):
    def test_offline_walk_forward_to_reports(self):
        with patch("socket.socket.connect", side_effect=AssertionError("Network access")):
            bt = example()
            wf = bt.walk_forward(dict(fast_ema=[3, 6], slow_ema=[8, 12]), train_bars=40,
                                 test_bars=20, objective="net_pnl", quantity=10, workers=2)
            self.assertEqual(wf["summary"]["net_pnl"], Decimal("215.30"))
            self.assertEqual(wf["summary"]["tested_folds"], 3)
            self.assertEqual(bt.monte_carlo(wf, simulations=10, seed=42)["baseline"]["net_pnl"],
                             wf["summary"]["net_pnl"])
            for result in wf["results"].values():
                self.assertEqual(len(result), 20)
                self.assertEqual(result.MARGIN_USED.iloc[-1], 0)
                report = bt.get_backtest_report(result)
                self.assertEqual(report["daily"].equity_change.sum(), result.NET_PNL.iloc[-1])

    def test_execution_prefix_and_rewind(self):
        bt = example()
        bt.set_trading_session()
        expected = bt.run_backtest(execute_orders=True, quantity=10)
        replay = bt.replay_candles(execute_orders=True, quantity=10)
        for _ in range(65):
            replay.step()
        prefix = replay.history()
        bt.prepare_backtest_data(bt.backtest_data.iloc[:65], warmup_bars=20)
        pd.testing.assert_frame_equal(prefix, bt.run_backtest(execute_orders=True, quantity=10))
        replay.reset()
        list(replay)
        pd.testing.assert_frame_equal(replay.history(), expected)
        self.assertEqual(replay.get_cost_summary(), expected.attrs["costs"])

    def test_portfolio_export_reconciliation(self):
        bt = BacktestEngine(initial_capital=10000)
        portfolio = bt.run_portfolio_backtest(
            dict(a=strategy([99, 100, 110, 105, 112]), b=strategy([99, 100, 95, 99, 96])),
            allocations=dict(a=60, b=30), workers=2)
        result = portfolio["result"]
        self.assertEqual(result.EQUITY.iloc[-1], 10076)
        with TemporaryDirectory() as temp:
            path = bt.export_backtest_report(result, Path(temp) / "result.zip")
            with ZipFile(path) as archive:
                self.assertIsNone(archive.testzip())
                with archive.open("trade_log.csv") as stream:
                    log = pd.read_csv(stream)
            self.assertEqual(set(log.member), {"a", "b"})
            self.assertEqual(log.net_pnl.sum(), 76)
            page = bt.export_backtest_chart(result, Path(temp) / "chart.html")
            self.assertIn("₹10,076.00", page.read_text(encoding="utf-8"))

    def test_short_derivative_ledger(self):
        bt = BacktestEngine(mode="POSITIONAL", initial_capital=2000, slippage=1, brokerage=2)
        prices = [11, 10, 7]
        frame = pd.DataFrame(dict(timestamp=pd.date_range("2026-01-27 15:27", periods=3, freq="min"),
                                  open=prices, high=prices, low=prices, close=prices))
        bt.prepare_derivative_data(frame, symbol="DEMO", instrument="PE", expiry="2026-01-27",
                                   lot_size=25, strike=100, direction="SHORT", margin_per_lot=500)
        bt.set_entry_conditions(("close", "==", 11))
        result = bt.run_backtest(execute_orders=True)
        expected = (Decimal("9.90") - Decimal("7.07")) * 25 - 4
        self.assertEqual(result.NET_PNL.iloc[-1], expected)
        self.assertEqual(result.EXIT_REASON.iloc[-1], "EXPIRY")
        self.assertEqual(bt.stress_test(result).loc["baseline", "net_pnl"], expected)
        self.assertEqual(bt.get_trade_log(result).net_pnl.iloc[0], expected)
