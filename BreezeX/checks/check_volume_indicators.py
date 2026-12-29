"""Offline volume checks with two synthetic IST sessions."""
from math import isclose
import pandas as pd
from breezex import IndicatorEngine


def main():
    prices = pd.Series([10, 12, 11, 20, 30])
    data = pd.DataFrame(dict(timestamp=pd.to_datetime(["2026-12-28 09:15", "2026-12-28 09:20",
        "2026-12-28 09:25", "2026-12-29 09:15", "2026-12-29 09:20"]),
        high=prices+1, low=prices-1, close=prices, volume=[100, 200, 50, 100, 90],
        is_closed=[True, True, True, True, False]))
    result = IndicatorEngine().calculate_indicators(data, {
        "vwap": True, "obv": True, "mfi": [2], "volume_sma": [2]}, completed_only=True)
    expected = {"VWAP": 3950/350, "OBV": 250, "MFI_2": 100*2400/2950, "VOLUME_SMA_2": 125}
    for key, value in expected.items():
        if not isclose(result[key].iloc[2], value) or not pd.isna(result[key].iloc[-1]):
            raise AssertionError(key)
    if result.VWAP.iloc[3] != 20:
        raise AssertionError("VWAP did not reset")
    print(result.to_string(index=False, float_format="{:.3f}".format))
    print("PASS volume indicators, IST reset and running candle exclusion")


if __name__ == "__main__":
    main()
