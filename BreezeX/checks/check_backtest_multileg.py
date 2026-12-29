"""Offline two-leg call spread on synthetic premium candles."""
import pandas as pd

from breezex import BacktestEngine


def bars(prices):
    return pd.DataFrame(dict(timestamp=pd.date_range("2026-01-27 15:26", periods=4, freq="min"),
                             open=prices, high=prices, low=prices, close=prices))


def main():
    bt = BacktestEngine(mode="POSITIONAL", brokerage=1)
    bt.set_entry_conditions(("lower_close", "==", 9))
    legs = {
        "lower": dict(data=bars([9, 10, 13, 15]), instrument="CE", strike=100, direction="LONG"),
        "upper": dict(data=bars([4, 5, 6, 7]), instrument="CE", strike=110, direction="SHORT",
                      margin_per_lot=500),
    }
    result = bt.run_multileg_backtest(legs, symbol="DEMO", expiry="2026-01-27", lot_size=25)
    print(result[["lower_qty", "upper_qty", "MARGIN_USED", "EQUITY", "EXIT_REASON"]])
    print("Net P&L", result.NET_PNL.iloc[-1])
    if result.NET_PNL.iloc[-1] != 71 or len(result.attrs["trades"]) != 4:
        raise AssertionError("Unexpected spread fills")


if __name__ == "__main__":
    main()
