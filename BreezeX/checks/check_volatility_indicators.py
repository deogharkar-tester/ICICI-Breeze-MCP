"""Synthetic volatility check without a Breeze session."""
from math import isclose
from statistics import pstdev

import pandas as pd
from breezex import IndicatorEngine


def main():
    close = pd.Series(range(1, 26), dtype=float)
    data = pd.DataFrame(dict(high=close+1, low=close-1, close=close, is_closed=close <= 24))
    frame = IndicatorEngine().calculate_indicators(
        data, {"ATR": True, "BOLLINGER_BANDS": True, "KELTNER_CHANNEL": True}, completed_only=True)
    width = 2 * pstdev(range(5, 25))
    expected = dict(ATR=2, BB_UPPER=14.5+width, BB_MIDDLE=14.5, BB_LOWER=14.5-width,
                    KC_UPPER=18.5, KC_MIDDLE=14.5, KC_LOWER=10.5)
    for column, value in expected.items():
        if not isclose(frame[column].iloc[-2], value) or not pd.isna(frame[column].iloc[-1]):
            raise AssertionError(f"Unexpected {column}")
    print(frame.tail(2).round(4).to_string(index=False))
    print("PASS ATR, Bollinger Bands, Keltner Channel and running candle exclusion")


if __name__ == "__main__":
    main()
