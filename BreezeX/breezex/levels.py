"""Confirmed swing prices and the most recent support and resistance."""
from .volatility_indicators import _prices


def _swing(values, left, right, *, high):
    # At row t, test the candidate at t-right against two disjoint windows.
    candidate = values.shift(right)
    before = candidate.shift().rolling(left)
    after = values.rolling(right)
    if high:
        match = (candidate > before.max()) & (candidate > after.max())
    else:
        match = (candidate < before.min()) & (candidate < after.min())
    return candidate.where(match)


def calculate(frame, kind, left, right):
    import pandas as pd
    prices = _prices(frame)
    # Bound pandas windows even for arbitrarily large user-supplied integers.
    limit = len(frame) + 1
    left, right = min(left, limit), min(right, limit)
    segments = prices.high.isna().cumsum()
    if kind in ("SWING_LOW", "GET_SUPPORT", "GET_SUPPORT_RESISTANCE"):
        low = _swing(prices.low, left, right, high=False)
        if kind == "SWING_LOW":
            return low
        support = low.groupby(segments, sort=False).ffill()
        if kind == "GET_SUPPORT":
            return support
    high = _swing(prices.high, left, right, high=True)
    if kind == "SWING_HIGH":
        return high
    resistance = high.groupby(segments, sort=False).ffill()
    if kind == "GET_RESISTANCE":
        return resistance
    return pd.DataFrame({"SUPPORT": support, "RESISTANCE": resistance})
