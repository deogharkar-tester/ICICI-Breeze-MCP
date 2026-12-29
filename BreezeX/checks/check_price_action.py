"""Offline price action check with synthetic candles."""
import pandas as pd
from breezex import IndicatorEngine


def main():
    ta = IndicatorEngine()
    bars = pd.DataFrame({
        "high": [10, 11, 13, 15, 14, 11],
        "low": [7, 8, 9, 10, 7, 5],
        "close": [9, 10, 11, 14, 9, 6],
    })
    result = ta.range_breakout(bars, period=2)
    print(bars.join(result))
    if result.index[result.BREAKOUT].tolist() != [3] or result.index[result.BREAKDOWN].tolist() != [5]:
        raise AssertionError("Unexpected range break")
    if not ta.is_breakout(bars, level=10).iloc[2] or not ta.lower_low(bars).iloc[5]:
        raise AssertionError("Unexpected price action")
    print("PASS price action and range breaks")


if __name__ == "__main__":
    main()
