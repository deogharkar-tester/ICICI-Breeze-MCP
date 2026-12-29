"""Deterministic OHLC pattern flags aligned to the last candle of each pattern."""
from .exceptions import ValidationError

NAMES = ("DOJI", "HAMMER", "INVERTED_HAMMER", "SHOOTING_STAR",
         "BULLISH_ENGULFING", "BEARISH_ENGULFING", "MORNING_STAR",
         "EVENING_STAR", "MARUBOZU", "INSIDE_BAR")
OHLC = ("open", "high", "low", "close")


def detect(name, frame, /):
    import pandas as pd
    o, h, l, c = (frame[key] for key in OHLC)
    if ((h < l) | (o > h) | (o < l) | (c > h) | (c < l)).any():
        raise ValidationError("Candle open and close must lie between low and high.")
    valid = frame[list(OHLC)].notna().all(axis=1)
    pair = valid & valid.shift(fill_value=False)
    triple = pair & valid.shift(2, fill_value=False)
    span = h - l
    body = (c - o).abs()
    top = o.where(o >= c, c)
    bottom = o.where(o <= c, c)
    upper, lower = h - top, bottom - l
    bull, bear = c > o, c < o
    small = body <= span * 0.1
    rising = c.shift() > c.shift(2)
    falling = c.shift() < c.shift(2)
    inverted = ~small & (upper >= 2 * body) & (lower <= span * 0.1)
    engulf = (top >= top.shift()) & (bottom <= bottom.shift()) & (body > body.shift())
    midpoint = ((o + c) / 2).shift(2)
    strong = body >= span * 0.5
    star = strong.shift(2, fill_value=False) & strong & (body.shift() <= body.shift(2) * 0.3)
    rules = {
        "DOJI": (valid, (span > 0) & small),
        "HAMMER": (triple, falling & ~small & (lower >= 2 * body) & (upper <= span * 0.1)),
        "INVERTED_HAMMER": (triple, falling & inverted),
        "SHOOTING_STAR": (triple, rising & inverted),
        "BULLISH_ENGULFING": (pair, bear.shift(fill_value=False) & bull & engulf),
        "BEARISH_ENGULFING": (pair, bull.shift(fill_value=False) & bear & engulf),
        "MORNING_STAR": (triple, star & bear.shift(2, fill_value=False) & bull
                         & (top.shift() <= bottom.shift(2)) & (c > midpoint)),
        "EVENING_STAR": (triple, star & bull.shift(2, fill_value=False) & bear
                         & (bottom.shift() >= top.shift(2)) & (c < midpoint)),
        "MARUBOZU": (valid, (span > 0) & (upper <= span * 0.05) & (lower <= span * 0.05)),
        "INSIDE_BAR": (pair, (h < h.shift()) & (l > l.shift())),
    }

    def flag(key):
        available, match = rules[key]
        return match.astype("boolean").where(available)

    if name is not None:
        return flag(name)
    return pd.DataFrame({key: flag(key) for key in NAMES})
