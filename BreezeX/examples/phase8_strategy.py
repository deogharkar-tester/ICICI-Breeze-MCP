"""Run a multi-timeframe strategy on synthetic candles without a broker login."""
import pandas as pd
from breezex import IndicatorEngine


def main():
    ta = IndicatorEngine()
    price = pd.Series([100 + (i % 60 if i % 120 < 60 else 60 - i % 60) / 10
                       for i in range(375)])
    bars = pd.DataFrame({
        "timestamp": pd.date_range("2026-01-05 09:15", periods=len(price), freq="min"),
        "open": price, "high": price + 1, "low": price - 1, "close": price, "volume": 100,
    })
    results = ta.calculate_mtf_indicators(bars, [5, 15], {"ema": [3, 6]})
    slow = results[15][["candle_end", "EMA_3", "EMA_6"]]
    # Use the last higher-timeframe candle that had closed at each decision time.
    joined = pd.merge_asof(results[5], slow, on="candle_end", direction="backward",
                           suffixes=("", "_15m"))
    buy = [("EMA_3", ">", "EMA_6"), ("EMA_3_15m", ">", "EMA_6_15m")]
    sell = [("EMA_3", "<", "EMA_6"), ("EMA_3_15m", "<", "EMA_6_15m")]
    joined["signal"] = ta.generate_signal(joined, buy, sell, completed_only=True)
    print(joined[["candle_end", "close", "signal"]].tail(10).to_string(index=False))


if __name__ == "__main__":
    main()
