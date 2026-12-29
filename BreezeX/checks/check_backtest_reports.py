"""Synthetic overnight trade with a temporary report archive."""
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import pandas as pd

from breezex import BacktestEngine


def main():
    prices = [99, 100, 110, 108]
    bars = pd.DataFrame(dict(timestamp=pd.to_datetime(["2026-01-23 15:28", "2026-01-23 15:29",
                                                       "2026-01-27 09:15", "2026-01-27 09:16"]),
                             open=prices, high=prices, low=prices, close=prices))
    bt = BacktestEngine(mode="POSITIONAL", brokerage=1)
    bt.prepare_backtest_data(bars)
    bt.set_entry_conditions(("close", "==", 99))
    bt.set_exit_conditions(("close", "==", 110))
    result = bt.run_backtest(execute_orders=True, quantity=10)
    report = bt.get_backtest_report(result)
    print(report["trade_log"][["entry_time", "exit_time", "quantity", "net_pnl"]])
    print(report["daily"][["date", "equity_change", "closing_equity"]])
    if report["summary"]["net_pnl"] != 78:
        raise AssertionError("Unexpected overnight P&L")
    with TemporaryDirectory() as folder:
        path = bt.export_backtest_report(result, Path(folder) / "report.zip")
        with ZipFile(path) as archive:
            print("Verified", sorted(archive.namelist()))
            if archive.testzip() or len(archive.namelist()) != len(report):
                raise AssertionError("Invalid report archive")


if __name__ == "__main__":
    main()
