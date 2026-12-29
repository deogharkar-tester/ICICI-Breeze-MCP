from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import pandas as pd

from breezex import BacktestEngine, ValidationError
from .test_backtest_multileg import engine, simulate


def setup_engine(**kwargs):
    prices = [99, 100, 110, 108]
    bars = pd.DataFrame(dict(timestamp=pd.to_datetime(["2026-01-23 15:28", "2026-01-23 15:29",
                                                       "2026-01-27 09:15", "2026-01-27 09:16"]),
                             open=prices, high=prices, low=prices, close=prices))
    bt = BacktestEngine(mode="POSITIONAL", **kwargs)
    bt.prepare_backtest_data(bars)
    bt.set_entry_conditions(("close", "==", 99))
    return bt


def report(bt):
    return bt.get_backtest_report(bt.run_backtest(execute_orders=True, quantity=10))


class BacktestReportTests(TestCase):
    def test_signal_exit(self):
        bt = setup_engine(brokerage=1)
        bt.set_exit_conditions(("close", "==", 110))
        r = report(bt)
        self.assertEqual(r["trade_log"].exit_reason.iloc[0], "SIGNAL")
        self.assertEqual(r["summary"]["net_pnl"], 78)
        self.assertEqual(r["summary"]["win_rate_pct"], 100)
        self.assertEqual(r["summary"]["max_drawdown"], 21)
        self.assertEqual(list(r["daily"].equity_change), [-1, 79])
        self.assertEqual(r["summary"]["peak_margin"], 1000)

    def test_open(self):
        r = report(setup_engine(brokerage=1))
        self.assertEqual(r["summary"]["open_trades"], 1)
        self.assertIsNone(r["summary"]["win_rate_pct"])
        self.assertEqual(r["summary"]["net_pnl"], -1)
        self.assertEqual(r["summary"]["closing_equity"], 100079)
        self.assertEqual(r["trade_log"].mtm_pnl.iloc[0], 79)
        self.assertEqual(r["trade_log"].duration.iloc[0], pd.Timedelta("3 days 17:48:00"))

    def test_costs(self):
        bt = setup_engine(slippage=1, brokerage=2)
        bt.set_trading_session(settle_at_end=True)
        r = report(bt)
        self.assertEqual(r["costs"]["slippage_cost"], Decimal("20.80"))
        self.assertEqual(r["trade_log"].net_pnl.iloc[0], Decimal("55.20"))
        self.assertEqual(r["trade_log"].exit_reason.iloc[0], "END_OF_BACKTEST")

    def test_rejected(self):
        r = report(setup_engine(initial_capital=1))
        self.assertEqual(r["summary"]["rejected_orders"], 1)
        self.assertTrue(r["trade_log"].empty)
        self.assertEqual(r["orders"].status.iloc[0], "REJECTED")
        self.assertEqual(r["summary"]["max_drawdown"], 0)

    def test_empty(self):
        bt = setup_engine()
        bt.set_entry_conditions(("close", ">", 200))
        r = report(bt)
        for k in ("orders", "fills", "trades", "trade_log"):
            self.assertTrue(r[k].empty)
            self.assertGreater(len(r[k].columns), 0)

    def test_multi_leg(self):
        bt = engine(brokerage=1)
        r = bt.get_backtest_report(simulate(bt))
        self.assertEqual(len(r["fills"]), 4)
        self.assertEqual(len(r["trade_log"]), 2)
        self.assertEqual(r["summary"]["wins"], 1)
        self.assertEqual(r["trades"].net_pnl.iloc[0], 46)
        self.assertEqual(r["trade_log"].net_pnl.sum(), 46)

    def test_snapshot(self):
        bt = setup_engine()
        result = bt.run_backtest(execute_orders=True)
        bt.configure_backtest(mode="INTRADAY")
        r = bt.get_backtest_report(result)
        self.assertEqual(r["summary"]["mode"], "POSITIONAL")
        r["fills"].loc[0, "quantity"] = 123
        self.assertEqual(bt.get_trade_log(result).quantity.iloc[0], 1)

    def test_invalid_inputs(self):
        bt = setup_engine()
        for value in [None, bt.run_backtest(), bt.run_backtest(execute_orders=True).iloc[:-1]]:
            with self.assertRaises(ValidationError):
                bt.get_backtest_report(value)

    def test_export(self):
        bt = setup_engine()
        result = bt.run_backtest(execute_orders=True)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "report.zip"
            bt.export_backtest_report(result, path)
            with ZipFile(path) as archive:
                self.assertEqual(len(archive.namelist()), 8)
                self.assertIn(b"OPEN", archive.read("trade_log.csv"))
            with self.assertRaises(FileExistsError):
                bt.export_backtest_report(result, path)

    def test_short_open_derivative(self):
        bt = BacktestEngine(mode="POSITIONAL")
        prices = [99, 100, 110, 108]
        data = pd.DataFrame(dict(timestamp=pd.date_range("2026-01-27 09:15", periods=4, freq="min"),
                                 open=prices, high=prices, low=prices, close=prices))
        bt.prepare_derivative_data(data, symbol="DEMO", instrument="PE", expiry="2026-01-27",
                                   strike=100, direction="SHORT", lot_size=10, margin_per_lot=500)
        bt.set_entry_conditions(("close", "==", 99))
        r = report(bt)
        self.assertEqual(r["trade_log"].direction.iloc[0], "SHORT")
        self.assertEqual(r["trade_log"].mtm_pnl.iloc[0], -80)
        self.assertEqual(r["summary"]["max_drawdown"], 100)

    def test_repeated_entries(self):
        bt = setup_engine(brokerage=1)
        bt.set_entry_conditions(("close", ">", 0))
        bt.set_trading_session(max_holding_bars=1)
        r = report(bt)
        self.assertEqual(list(r["trade_log"].trade_id), [1, 2])
        self.assertEqual(r["summary"]["losses"], 2)
        self.assertEqual(r["summary"]["net_pnl"], -4)
