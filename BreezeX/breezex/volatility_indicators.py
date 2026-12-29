"""Shared candle validation, true range and volatility bands."""
from math import isfinite

from .exceptions import ValidationError
from .smoothing import _seeded_ema


def _positive(value, label):
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        number = 0
    if isinstance(value, bool) or not isfinite(number) or number <= 0:
        raise ValidationError(f"Use a finite positive {label}.")
    return number


def _prices(frame, *, close=False):
    columns = ["high", "low", "close"] if close else ["high", "low"]
    prices = frame[columns]
    if (prices.high < prices.low).any():
        raise ValidationError("Candle high cannot be below low.")
    return prices.where(prices.notna().all(axis=1), axis=0)


def _true_range(prices):
    import pandas as pd
    previous = prices.close.shift()
    return pd.concat([prices.high - prices.low, (prices.high - previous).abs(),
                      (prices.low - previous).abs()], axis=1).max(axis=1)


def _atr(prices, period):
    return _seeded_ema(_true_range(prices), period, wilder=True)


def atr(frame, period=14):
    return _atr(_prices(frame, close=True), period)


def _bands(prefix, middle, width):
    import pandas as pd
    return pd.DataFrame({f"{prefix}_UPPER": middle + width, f"{prefix}_MIDDLE": middle,
                         f"{prefix}_LOWER": middle - width})


def bollinger(values, period, std_dev):
    factor = _positive(std_dev, "std_dev")
    window = values.rolling(min(period, len(values) + 1))
    return _bands("BB", window.mean(), factor * window.std(ddof=0))


def keltner(frame, values, period, atr_period, multiplier):
    factor = _positive(multiplier, "multiplier")
    prices = _prices(frame, close=True)
    # Restart both components at a missing source or incomplete HLC bar.
    valid = values.notna() & prices.close.notna()
    middle = _seeded_ema(values.where(valid), period)
    width = factor * _atr(prices.where(valid, axis=0), atr_period)
    return _bands("KC", middle, width)
