"""Offline check for all five moving averages on a linear price series."""
from math import isclose

import pandas as pd
from breezex import IndicatorEngine


def main():
    engine = IndicatorEngine()
    candles = pd.DataFrame({"close": range(1, 9), "is_closed": [True] * 7 + [False]})
    expected = {"SMA": 6, "EMA": 6, "WMA": 38 / 6, "DEMA": 7, "TEMA": 7}
    output = engine.calculate_indicators(candles, {key: [3] for key in expected}, completed_only=True)
    for key, value in expected.items():
        series = output[key + "_3"]
        if not isclose(series.iloc[-2], value) or not pd.isna(series.iloc[-1]):
            raise AssertionError(f"Unexpected {key} result")
    print(output.to_string(index=False))
    print("PASS moving averages, warm-up and running candle exclusion")


if __name__ == "__main__":
    main()
