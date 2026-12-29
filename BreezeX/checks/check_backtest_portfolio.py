"""Compare two independently funded strategies on synthetic daily prices."""
import pandas as pd

from breezex import BacktestEngine


def strategy(prices):
    bars = pd.DataFrame(dict(timestamp=pd.date_range("2026-01-05", periods=5, freq="D"),
                             open=prices, high=prices, low=prices, close=prices))
    member = BacktestEngine(mode="POSITIONAL", brokerage=1)
    member.prepare_backtest_data(bars, timeframe="1day")
    member.set_entry_conditions(("close", "==", 99))
    member.set_position_sizing(quantity=10)
    member.set_trading_session(settle_at_end=True)
    return member


if __name__ == "__main__":
    trend = strategy([99, 100, 110, 105, 112])
    hedge = strategy([99, 100, 95, 99, 96])
    bt = BacktestEngine(initial_capital=10000)
    portfolio = bt.run_portfolio_backtest(
        {"Trend": trend, "Hedge": hedge}, allocations={"Trend": 60, "Hedge": 30})
    print(portfolio["comparison"][["rank", "initial_capital", "net_pnl", "contribution_pct"]])
    print(portfolio["correlation"])
    print("Portfolio net P&L", portfolio["summary"]["net_pnl"])
    if portfolio["summary"]["closing_equity"] != 10076 or portfolio["result"].attrs["idle_cash"] != 1000:
        raise AssertionError("Portfolio reconciliation failed")
