"""Compare basket targets on synthetic option candles, without broker access."""
import pandas as pd

from breezex import BacktestEngine, OptionStrategyEngine


def bars(prices):
    times = pd.date_range("2026-01-27 15:24", periods=len(prices), freq="min")
    return pd.DataFrame(dict(timestamp=times, open=prices, high=prices, low=prices, close=prices))


def example():
    plan = OptionStrategyEngine().vertical_spread("DEMO", strikes=[100, 110], expiry="2026-01-27")
    candles = {"long_call": bars([9, 10, 12, 13, 11, 9]), "short_call": bars([4, 5, 5, 5, 5, 5])}
    engine = BacktestEngine(mode="POSITIONAL", brokerage=1)
    engine.set_entry_conditions(("long_call_close", "==", 9))
    return plan, engine, candles, dict(lot_size=25, margins={"short_call": 500})


def main():
    plan, engine, candles, settings = example()
    search = plan.optimize(engine, candles, {"target": [50, 75, None]}, objective="net_pnl", **settings)
    print(search["trials"][["rank", "params", "net_pnl", "max_drawdown", "closed_trades"]])
    baseline = plan.backtest(engine, candles, **settings)
    print(engine.compare_strategies({"baseline": baseline, "selected": search["best_result"]})[
        ["rank", "net_pnl", "return_pct"]])
    if search["best_params"] != {"target": 50} or search["best_score"] != 71:
        raise AssertionError("Expected a three-point spread gain less four fills of brokerage")


if __name__ == "__main__":
    main()
