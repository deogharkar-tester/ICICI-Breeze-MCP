"""Offline equity path with a 10% gain followed by a 10% decline."""
import pandas as pd

from breezex import BacktestEngine


def main():
    prices = [100, 110, 99]
    bars = pd.DataFrame(dict(timestamp=pd.to_datetime(["2026-01-05", "2026-01-06",
                                                        "2026-01-07"]),
                             open=[100, 100, 110], high=[100, 110, 110], low=[100, 100, 99],
                             close=prices))
    bt = BacktestEngine(initial_capital=1000, mode="POSITIONAL")
    bt.prepare_backtest_data(bars, timeframe="1day")
    bt.set_entry_conditions(("close", "==", 100))
    bt.set_trading_session(settle_at_end=True)
    result = bt.run_backtest(execute_orders=True, quantity=10)
    metrics = bt.get_performance_metrics(result)
    for key in ("net_pnl", "max_drawdown_pct", "sharpe_ratio", "sortino_ratio", "expectancy"):
        print(key, format(metrics[key].normalize(), "f"))
    if metrics["net_pnl"] != -10 or metrics["max_drawdown_pct"] != 10 or metrics["sharpe_ratio"] != 0:
        raise AssertionError("Unexpected performance statistics")


if __name__ == "__main__":
    main()
