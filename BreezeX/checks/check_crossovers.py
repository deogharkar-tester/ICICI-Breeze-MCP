"""Offline crossover check with synthetic candles."""
import pandas as pd
from breezex import IndicatorEngine


def main():
    ta = IndicatorEngine()
    bars = pd.DataFrame({"close": [3, 2, 1, 2, 3, 2, 1]})
    data = ta.calculate_indicators(bars, {"sma": [2, 3]})
    data["up"] = ta.crossover(data, "SMA_2", "SMA_3")
    data["down"] = ta.crossunder(data, "SMA_2", "SMA_3")
    print(data)
    if data.index[data.up].tolist() != [4] or data.index[data.down].tolist() != [6]:
        raise AssertionError("Unexpected crossover locations")
    print("PASS crossover and crossunder")


if __name__ == "__main__":
    main()
