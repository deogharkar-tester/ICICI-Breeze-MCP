"""Reproducible trade resampling on synthetic candles."""
import pandas as pd

from breezex import BacktestEngine


def example():
    prices = []
    for change in [4, -3, 2, 7, -5, -1, 3, 2, -2, 4, -3, 1]:
        prices.extend([100, 100, 100 + change])
    data = pd.DataFrame(dict(timestamp=pd.date_range("2026-01-05 09:15", periods=len(prices), freq="min"),
                             open=prices, close=prices, high=prices, low=prices,
                             enter=[True, False, False] * 12))
    bt = BacktestEngine(initial_capital=2000, brokerage=1)
    bt.prepare_backtest_data(data)
    bt.set_entry_conditions("enter")
    bt.set_trading_session(max_holding_bars=2)
    return bt, bt.run_backtest(execute_orders=True, quantity=10)


if __name__ == "__main__":
    bt, result = example()
    mc = bt.monte_carlo(result, simulations=1000, seed=42, drawdown_limit_pct=5)
    stress = bt.stress_test(result)
    print(mc["summary"])
    print(mc["percentiles"][["net_pnl", "max_drawdown_pct"]])
    print(stress[["closed_trades", "net_pnl", "max_drawdown_pct"]])
    if mc["baseline"]["net_pnl"] != result.NET_PNL.iloc[-1] or len(mc["simulations"]) != 1000:
        raise AssertionError("Simulation does not reconcile")
