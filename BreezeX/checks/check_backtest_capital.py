"""Offline checks of sizing, compounding, margin release and rejection."""
import pandas as pd
from breezex import BacktestEngine


def main():
    bt = BacktestEngine(initial_capital=10000)
    prices = [100, 100, 120, 100, 90]
    bars = pd.DataFrame({
        "timestamp": pd.date_range("2026-01-05 09:15", periods=5, freq="min"),
        "open": prices, "high": prices, "low": prices, "close": prices,
        "entry": [True, False, True, False, False],
    })
    bt.prepare_backtest_data(bars)
    bt.set_entry_conditions("entry")
    bt.set_exit_conditions(("entry", "==", False))
    bt.set_position_sizing(allocation_percent=50, lot_size=5, compound=True)
    result = bt.run_backtest(execute_orders=True)
    print(result[["POSITION_QTY", "BALANCE", "MARGIN_USED", "AVAILABLE_CAPITAL"]])
    print(result.attrs["capital"])
    if result.POSITION_QTY.tolist() != [0, 50, 0, 55, 0]:
        raise AssertionError("Unexpected compounded quantity")
    if result.AVAILABLE_CAPITAL.tolist() != [10000, 5000, 11000, 5500, 10450]:
        raise AssertionError("Incorrect capital ledger")
    rejected = bt.run_backtest(execute_orders=True, quantity=105)
    if rejected.attrs["trades"] or rejected.attrs["orders"][0]["status"] != "REJECTED":
        raise AssertionError("Unaffordable fixed entry was accepted")
    print("PASS compounding, margin release and insufficient capital rejection")


if __name__ == "__main__":
    main()
