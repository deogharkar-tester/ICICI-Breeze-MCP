"""Replay a fixed bull call spread offline against synthetic one-minute premiums."""
from breezex import BacktestEngine, OptionStrategyEngine

if __package__:
    from .check_backtest_multileg import bars
else:
    from check_backtest_multileg import bars


def main():
    plan = OptionStrategyEngine().vertical_spread("DEMO", strikes=[100, 110], expiry="2026-01-27")
    candles = {"long_call": bars([9, 10, 13, 15]), "short_call": bars([4, 5, 6, 7])}
    engine = BacktestEngine(mode="POSITIONAL", brokerage=1)
    engine.set_entry_conditions(("net_premium", "==", 5))
    result = plan.backtest(engine, candles, lot_size=25, margins={"short_call": 500})
    print(result[["timestamp", "net_premium", "POSITION_OPEN", "EQUITY", "EXIT_REASON"]])
    print("Net P&L", result.NET_PNL.iloc[-1])
    if result.NET_PNL.iloc[-1] != 71 or len(result.attrs["trades"]) != 4:
        raise AssertionError("Expected 75 gross less four units of brokerage")


if __name__ == "__main__":
    main()
