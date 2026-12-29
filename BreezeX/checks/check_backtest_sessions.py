"""Compare intraday square-off with a positional gap using synthetic candles."""
import pandas as pd
from breezex import BacktestEngine


def main():
    bars = pd.DataFrame({
        "timestamp": pd.to_datetime(["2026-01-23 15:28", "2026-01-23 15:29",
                                     "2026-01-27 09:15", "2026-01-27 09:16"]),
        "open": [99, 100, 90, 92], "high": [100, 104, 92, 95],
        "low": [98, 99, 89, 91], "close": [99, 103, 91, 94],
    })
    bt = BacktestEngine(mode="INTRADAY")
    bt.prepare_backtest_data(bars)
    bt.set_entry_conditions(("close", "==", 99))
    bt.set_stoploss(points=5)
    bt.set_trading_session(entry_start="09:15", entry_end="15:30", settle_at_end=True)
    intraday = bt.run_backtest(execute_orders=True)
    bt.configure_backtest(mode="POSITIONAL")
    positional = bt.run_backtest(execute_orders=True)
    for result in (intraday, positional):
        exit_trade = result.attrs["trades"][-1]
        print(exit_trade["filled_at"], exit_trade["exit_reason"], result.NET_PNL.iloc[-1])
    if intraday.NET_PNL.iloc[-1] != 3 or positional.NET_PNL.iloc[-1] != -10:
        raise AssertionError("Unexpected session results")
    if intraday.EXIT_REASON.iloc[1] != "SQUARE_OFF" or positional.EXIT_REASON.iloc[2] != "STOPLOSS":
        raise AssertionError("Unexpected exit priority")
    print("PASS intraday square-off and positional gap protection")


if __name__ == "__main__":
    main()
