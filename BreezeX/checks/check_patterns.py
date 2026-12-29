"""Recognize patterns on synthetic candles without a broker session."""
import pandas as pd
from breezex import IndicatorEngine


def main():
    ta = IndicatorEngine()
    bars = pd.DataFrame({
        "open": [20, 9, 9, 17],
        "high": [21, 10, 18, 18],
        "low": [9, 7, 9, 16],
        "close": [10, 8, 17, 17],
        "is_closed": [True, True, True, False],
    })
    flags = ta.detect_patterns(bars, completed_only=True)
    print(flags[["MORNING_STAR", "BULLISH_ENGULFING", "DOJI"]])
    if not flags.MORNING_STAR.iloc[2] or not flags.iloc[3].isna().all():
        raise AssertionError("Unexpected pattern or open candle result")
    pd.testing.assert_series_equal(flags.MORNING_STAR, ta.morning_star(bars, completed_only=True))
    print("PASS candlestick patterns")


if __name__ == "__main__":
    main()
