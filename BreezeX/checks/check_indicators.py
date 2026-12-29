"""Offline indicator framework demonstration, without a client or credentials."""
import pandas as pd
from breezex import IndicatorEngine


def main():
    engine = IndicatorEngine()
    candles = pd.DataFrame({
        "timestamp": pd.date_range("2026-12-28 09:15", periods=4, freq="5min"),
        "high": [102, 104, 103, 110], "low": [98, 100, 99, 100],
        "close": [100, 103, 101, 109], "is_closed": [True, True, True, False],
    })
    engine.register_indicator("range_inr", lambda frame: frame.high - frame.low,
                              required_columns=["high", "low"])
    result = engine.calculate_indicators(candles, {"HL2": True, "HLC3": {}, "CHANGE": [1, 2],
                                                   "range_inr": True}, completed_only=True)
    if (result.CHANGE_1.dropna().tolist() != [3, -2] or result.CHANGE_2.dropna().tolist() != [1]
            or result.RANGE_INR.dropna().tolist() != [4, 4, 4] or not pd.isna(result.HL2.iloc[-1])):
        raise AssertionError("Indicator calculation or closed-candle filtering failed")
    print(result.to_string(index=False))
    print("PASS built-ins, custom indicator, period warm-up and running candle exclusion")


if __name__ == "__main__":
    main()
