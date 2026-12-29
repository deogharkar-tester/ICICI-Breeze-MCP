"""Offline swing confirmation and level update check."""
import pandas as pd
from breezex import IndicatorEngine


def main():
    ta = IndicatorEngine()
    bars = pd.DataFrame({
        "high": [10, 11, 15, 12, 11, 10, 12, 14, 11, 10],
        "low": [7, 8, 9, 7, 6, 4, 8, 9, 6, 5],
    })
    levels = ta.get_support_resistance(bars, left=2, right=2)
    print(bars.join(levels))
    if levels.RESISTANCE.first_valid_index() != 4 or levels.SUPPORT.first_valid_index() != 7:
        raise AssertionError("Incorrect confirmation time")
    if levels.iloc[-1].tolist() != [4, 14]:
        raise AssertionError("Incorrect latest levels")
    print("PASS support and resistance")


if __name__ == "__main__":
    main()
