"""Offline checks on a synthetic rising candle series."""
from math import isclose

import pandas as pd
from breezex import IndicatorEngine


def main():
    engine = IndicatorEngine()
    price = pd.Series(range(1, 42), dtype=float)
    bars = pd.DataFrame({"high": price + 1, "low": price - 1, "close": price,
                         "is_closed": price <= 40})
    result = engine.calculate_indicators(
        bars, {name: True for name in ("RSI", "MACD", "STOCHASTIC", "CCI", "ROC")},
        completed_only=True)
    expected = {"RSI": 100, "MACD": 7, "MACD_SIGNAL": 7, "MACD_HIST": 0,
                "STOCH_K": 100 * 14 / 15, "STOCH_D": 100 * 14 / 15,
                "CCI": 9.5 / (0.015 * 5), "ROC": 100 / 3}
    for column, value in expected.items():
        if not isclose(result[column].iloc[-2], value, abs_tol=1e-10) or not pd.isna(result[column].iloc[-1]):
            raise AssertionError(f"Unexpected {column}")
    print(result.tail(2).to_string(index=False))
    print("PASS five momentum indicators and running candle exclusion")


if __name__ == "__main__":
    main()
