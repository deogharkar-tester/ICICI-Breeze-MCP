"""An offline moving-average experiment. All prices are invented."""
from pathlib import Path
from tempfile import mkdtemp

import pandas as pd
from breezex import BacktestEngine


def ask(label, default, low, high):
    while True:
        answer = input(f"{label} ({low}-{high}) [{default}]: ").strip()
        if not answer:
            return default
        if answer.isdecimal() and len(answer) <= 3 and low <= int(answer) <= high:
            return int(answer)
        print(f"Enter a whole number from {low} to {high}.")


def run(period, quantity, fee):
    # Each minute opens where the previous minute closed.
    closes = [100, 99, 98, 101, 104, 106, 105, 103, 102, 100]
    bars = pd.DataFrame({
        "timestamp": pd.date_range("2026-01-05 09:15", periods=len(closes), freq="min"),
        "open": [100] + closes[:-1],
        "close": closes,
    })
    bars["high"] = bars[["open", "close"]].max(axis=1) + 1
    bars["low"] = bars[["open", "close"]].min(axis=1) - 1

    # Change these rules to test your own idea.
    bt = BacktestEngine(initial_capital=10000, brokerage=fee)
    bt.prepare_backtest_data(bars)
    average = f"SMA_{period}"
    bt.register_strategy("Practice", indicators={"sma": [period]})
    bt.set_entry_conditions(("close", ">", average))
    bt.set_exit_conditions(("close", "<", average))
    bt.set_trading_session(settle_at_end=True)

    result = bt.run_backtest(execute_orders=True, quantity=quantity)
    columns = ["timestamp", "open", "close", average, "SIGNAL", "POSITION_QTY", "NET_PNL"]
    print(result[columns].round({average: 2}).to_string(index=False))
    print(f"Final result: ₹{result.NET_PNL.iloc[-1]:.2f}")
    path = Path(mkdtemp(prefix="breezex-")) / "practice.html"
    print("Open this chart in your browser:", bt.export_backtest_chart(result, path).as_uri())


if __name__ == "__main__":
    run(ask("Minutes in the average", 3, 2, 5),
        ask("Units per trade", 10, 1, 50),
        ask("Fee in rupees per order", 0, 0, 20))
