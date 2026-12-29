"""Price comparisons and close-confirmed breaks of prior candle ranges."""
from .exceptions import ValidationError
from .volatility_indicators import _prices


def compare(column, higher, frame, period=1):
    values = frame[column]
    prior = values.shift(min(period, len(values)))
    match = values > prior if higher else values < prior
    return match.astype("boolean").where(values.notna() & prior.notna())


def range_breakout(frame, period=20):
    import pandas as pd
    prices = _prices(frame, close=True)
    if ((frame.close > frame.high) | (frame.close < frame.low)).any():
        raise ValidationError("Candle close must lie between low and high.")
    window = min(period, len(frame) + 1)
    high = prices.high.shift().rolling(window).max()
    low = prices.low.shift().rolling(window).min()
    valid = high.notna() & low.notna() & prices.close.notna()
    return pd.DataFrame({
        "RANGE_HIGH": high, "RANGE_LOW": low,
        "BREAKOUT": (prices.close > high).astype("boolean").where(valid),
        "BREAKDOWN": (prices.close < low).astype("boolean").where(valid),
    })


def cross_level(close, level, up):
    # Compare both closes against the same level known on the prior candle.
    previous = close.shift()
    valid = close.notna() & previous.notna() & level.notna()
    if up:
        match = (previous <= level) & (close > level)
    else:
        match = (previous >= level) & (close < level)
    return match.astype("boolean").where(valid)
