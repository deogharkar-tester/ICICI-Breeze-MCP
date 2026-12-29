"""Run from BreezeX with the editable install. No login required."""
import pandas as pd
from breezex import IndicatorEngine


def main():
    close = pd.Series(range(100, 180))
    bars = pd.DataFrame({
        "timestamp": pd.bdate_range("2026-01-01", periods=len(close)),
        "high": close + 2, "low": close - 2, "close": close,
    })
    result = IndicatorEngine().calculate_indicators(bars, {
        "ichimoku": True, "donchian_channel": True, "pivot_points": True,
    })
    expected = {"SENKOU_A": 144.75, "SENKOU_B": 127.5, "DC_UPPER": 181,
                "DC_LOWER": 158, "PIVOT": 178, "R1": 180, "S1": 176}
    for column, value in expected.items():
        if result[column].iloc[-1] != value:
            raise AssertionError(f"Unexpected {column} value")
    print(result[list(expected)].tail().to_string(index=False))
    print("PASS advanced indicators")


if __name__ == "__main__":
    main()
