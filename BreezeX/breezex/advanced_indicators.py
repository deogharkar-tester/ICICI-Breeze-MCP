"""Price channels, time-aligned Ichimoku and classic floor pivots."""
from .volatility_indicators import _prices


def _range(prices, period):
    window = min(period, len(prices) + 1)
    upper = prices.high.rolling(window).max()
    lower = prices.low.rolling(window).min()
    return upper, (upper + lower) / 2, lower


def donchian_channel(frame, period=20):
    import pandas as pd
    upper, middle, lower = _range(_prices(frame), period)
    return pd.DataFrame({"DC_UPPER": upper, "DC_MIDDLE": middle, "DC_LOWER": lower})


def ichimoku(frame, conversion_period=9, base_period=26, span_b_period=52, displacement=26):
    import pandas as pd
    prices = _prices(frame)
    conversion = _range(prices, conversion_period)[1]
    base = _range(prices, base_period)[1]
    span_b = _range(prices, span_b_period)[1]
    offset = min(displacement, len(frame))
    # Keep Chikou at observation time. Backdating it would expose future closes.
    return pd.DataFrame({
        "TENKAN": conversion, "KIJUN": base,
        "SENKOU_A": ((conversion + base) / 2).shift(offset),
        "SENKOU_B": span_b.shift(offset), "CHIKOU_CURRENT": frame.close,
    })


def pivot_points(frame):
    import pandas as pd
    prices = _prices(frame, close=True)
    if "timestamp" in frame or isinstance(frame.index, pd.DatetimeIndex):
        times = pd.DatetimeIndex(pd.to_datetime(frame.timestamp)) if "timestamp" in frame else frame.index
        if times.tz is not None:
            times = times.tz_convert("Asia/Kolkata")
        days = times.normalize()
        groups = prices.groupby(days, sort=False)
        daily = groups.agg({"high": "max", "low": "min", "close": "last"})
        # Reject incomplete source days instead of silently skipping missing bars.
        daily = daily.where(groups.close.count() == groups.size(), axis=0)
        prior = daily.shift().reindex(days).set_axis(frame.index)
    else:
        prior = prices.shift()
    high, low = prior.high, prior.low
    pivot = (high + low + prior.close) / 3
    width = high - low
    return pd.DataFrame({
        "PIVOT": pivot, "R1": 2 * pivot - low, "S1": 2 * pivot - high,
        "R2": pivot + width, "S2": pivot - width,
        "R3": high + 2 * (pivot - low), "S3": low - 2 * (high - pivot),
    })
