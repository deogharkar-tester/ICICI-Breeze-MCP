"""Offline comparison of preset, declarative and callback strategies."""
import pandas as pd

from breezex import BacktestEngine


def main():
    bt = BacktestEngine(initial_capital=100000)
    bars = pd.DataFrame({
        "timestamp": pd.date_range("2026-01-05 09:15", periods=9, freq="min"),
        "open": 3, "high": 6, "low": 1, "close": [4, 3, 2, 1, 2, 3, 4, 3, 2],
    })
    bt.prepare_backtest_data(bars, timeframe=1, warmup_bars=3)
    bt.register_strategy("EMA_CROSSOVER", fast_ema=2, slow_ema=3)
    result = bt.run_backtest()
    print(result[["candle_end", "close", "EMA_2", "EMA_3", "SIGNAL"]].to_string(index=False))
    if result.SIGNAL.dropna().tolist() != ["HOLD", "HOLD", "BUY", "HOLD", "HOLD", "SELL"]:
        raise AssertionError("Unexpected EMA crossover results")

    bt.register_strategy("rules", indicators={"ema": [2, 3]})
    bt.set_entry_conditions(("EMA_2", "crossover", "EMA_3"))
    bt.set_exit_conditions(("EMA_2", "crossunder", "EMA_3"))
    pd.testing.assert_series_equal(result.SIGNAL, bt.run_backtest().SIGNAL)

    def decide(history, fast, slow):
        spread = history[fast] - history[slow]
        previous, current = spread.iloc[-2:]
        if previous <= 0 < current:
            return "BUY"
        if previous >= 0 > current:
            return "SELL"
        return "HOLD"

    bt.register_strategy("callback", decide, indicators={"ema": [2, 3]},
                         fast="EMA_2", slow="EMA_3")
    pd.testing.assert_series_equal(result.SIGNAL, bt.run_backtest().SIGNAL)
    if bt.cash != 100000:
        raise AssertionError("Signal evaluation changed cash")
    print("PASS preset, rule and callback signals agree")


if __name__ == "__main__":
    main()
