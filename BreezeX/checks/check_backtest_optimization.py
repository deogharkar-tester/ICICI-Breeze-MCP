"""Run a small EMA grid against synthetic candles."""
from math import sin

import pandas as pd

from breezex import BacktestEngine


def example():
    prices = [round(100 + 8 * sin(i / 5) + i / 10, 2) for i in range(120)]
    opens = [prices[0], *prices[:-1]]
    bars = pd.DataFrame(dict(timestamp=pd.date_range("2026-01-05 09:15", periods=120, freq="min"),
                             open=opens, high=list(map(max, opens, prices)),
                             low=list(map(min, opens, prices)), close=prices))
    bt = BacktestEngine(brokerage=1)
    bt.prepare_backtest_data(bars, warmup_bars=20)
    bt.set_trading_session(settle_at_end=True)
    bt.register_strategy("EMA_CROSSOVER")
    return bt


if __name__ == "__main__":
    bt = example()
    search = bt.grid_search(
        {"fast_ema": [3, 6, 9], "slow_ema": [8, 12, 18]},
        constraint=lambda p: p["fast_ema"] < p["slow_ema"],
        objective="net_pnl", quantity=10,
    )
    print(search["trials"][["rank", "params", "status", "score"]].to_string(index=False))
    print("Best parameters", search["best_params"])
    bt.register_strategy("EMA_CROSSOVER", **search["best_params"])
    direct = bt.run_backtest(execute_orders=True, quantity=10)
    pd.testing.assert_frame_equal(search["best_result"], direct)
    if search["best_score"] != direct.NET_PNL.iloc[-1]:
        raise AssertionError("Winning score does not reconcile with the direct replay")
