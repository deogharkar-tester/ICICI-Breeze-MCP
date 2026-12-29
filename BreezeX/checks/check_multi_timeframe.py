"""Offline multi-timeframe example using one synthetic session."""
import pandas as pd
from breezex import IndicatorEngine


def main():
    ta = IndicatorEngine()
    price = pd.Series(range(100, 475))
    bars = pd.DataFrame({
        "timestamp": pd.date_range("2026-01-05 09:15", periods=375, freq="min"),
        "open": price, "high": price + 2, "low": price - 1,
        "close": price + 1, "volume": 100,
    })
    five = ta.resample_candles(bars, 5)
    frames = ta.get_multi_timeframe_data(bars, [5, 15, 60, "DAY"])
    results = ta.calculate_mtf_indicators(bars, [5, 15], {"ema": [9, 21], "rsi": [14]})
    print(results[15][["candle_end", "EMA_9", "EMA_21", "RSI_14"]].tail(2))
    trend = ta.get_mtf_trend(bars, [5, 15, 60])
    print(trend.to_string())
    pd.testing.assert_frame_equal(five, frames[5])
    if [len(frame) for frame in frames.values()] != [75, 25, 7, 1]:
        raise AssertionError("Incorrect session aggregation")
    if trend.trend.tolist() != ["BULLISH", "BULLISH", "INSUFFICIENT_DATA"]:
        raise AssertionError("Unexpected trend")
    print("PASS multi-timeframe analysis")


if __name__ == "__main__":
    main()
