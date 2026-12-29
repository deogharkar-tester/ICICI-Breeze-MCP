"""Shared exponential and Wilder smoothing for technical indicators."""
from math import fsum, isnan


def _seeded_ema(values, period, *, wilder=False, initial=None):
    """Start each contiguous segment with an SMA, then update recursively."""
    import pandas as pd
    if period == 1:
        return values
    if initial is None and period > len(values):
        return pd.Series(float("nan"), index=values.index, dtype="float64")
    alpha = 1 / period if wilder else 2 / (period + 1)
    result = []
    seed = []
    previous = initial
    for value in values:
        if isnan(value):
            seed.clear()
            previous = None
        elif previous is None:
            seed.append(value)
            if len(seed) == period:
                previous = fsum(seed) / period
                seed.clear()
        else:
            previous += alpha * (value - previous)
        result.append(previous)
    return pd.Series(result, index=values.index, dtype="float64")
