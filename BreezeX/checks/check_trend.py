"""Offline verification of trend changes and closed-candle filtering."""
from math import isclose

import pandas as pd
from breezex import IndicatorEngine


def main():
    price = pd.Series([10, 11, 12, 13, 14, 10, 9, 8, 12, 14])
    bars = pd.DataFrame({"high": price + 1, "low": price - 1, "close": price,
                         "is_closed": [True] * 9 + [False]})
    result = IndicatorEngine().calculate_indicators(bars, {
        "supertrend": {"period": 2, "multiplier": 1}, "adx": [2],
        "parabolic_sar": True, "aroon": [2],
    }, completed_only=True)
    columns = ["SUPERTREND_DIRECTION_2", "ADX_2", "PARABOLIC_SAR", "AROON_OSC_2"]
    if (result[columns[0]].dropna().tolist() != [-1, -1, -1, 1, -1, -1, -1, 1]
            or not isclose(result.ADX_2.iloc[5], 80)
            or result.PARABOLIC_SAR.iloc[5] != 15 or result.AROON_OSC_2.iloc[7] != -100
            or not result[columns].iloc[-1].isna().all()):
        raise AssertionError("Unexpected trend result")
    print(result[["close", *columns]].round(3).to_string(index=False))
    print("PASS four trend indicators, reversals and running candle exclusion")


if __name__ == "__main__":
    main()
