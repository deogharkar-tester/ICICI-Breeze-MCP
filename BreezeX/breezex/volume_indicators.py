"""Volume indicators using per-candle volume and chronological prices."""
from .exceptions import ValidationError


def _volume(frame):
    if (frame.volume < 0).any():
        raise ValidationError("Candle volume cannot be negative.")
    return frame.volume


def _typical(frame):
    if (frame.high < frame.low).any():
        raise ValidationError("Candle high cannot be below low.")
    return (frame.high + frame.low + frame.close) / 3


def vwap(frame, *, reset_daily=True):
    """Cumulative typical price weighted by known volume, grouped by IST date."""
    import pandas as pd
    if type(reset_daily) is not bool:
        raise ValidationError("Use a boolean reset_daily.")
    price = _typical(frame)
    volume = _volume(frame).where(price.notna())
    value = price * volume
    if reset_daily and ("timestamp" in frame or isinstance(frame.index, pd.DatetimeIndex)):
        times = pd.DatetimeIndex(pd.to_datetime(frame.timestamp)) if "timestamp" in frame else frame.index
        if times.tz is not None:
            times = times.tz_convert("Asia/Kolkata")
        days = times.normalize()
        total = volume.groupby(days, sort=False).cumsum()
        cost = value.groupby(days, sort=False).cumsum()
    else:
        total, cost = volume.cumsum(), value.cumsum()
    return cost / total.where(total > 0)


def obv(frame):
    """Seed each continuous run with its initial volume, then accumulate signed volume."""
    volume = _volume(frame).where(frame.close.notna())
    move = frame.close.diff()
    signed = volume.where(move > 0, -volume).mask(move == 0, 0)
    signed = signed.where(volume.shift().notna(), volume).where(volume.notna())
    return signed.groupby(volume.isna().cumsum(), sort=False).cumsum()


def mfi(frame, period=14):
    """Positive money flow as a percentage of total directional money flow."""
    price = _typical(frame)
    volume = _volume(frame)
    if (price < 0).any():
        raise ValidationError("MFI requires nonnegative typical prices.")
    change = price.diff()
    raw = price * volume
    valid = change.notna() & volume.notna()
    window = min(period, len(frame) + 1)
    positive = raw.where(change > 0, 0).where(valid).rolling(window).sum()
    negative = raw.where(change < 0, 0).where(valid).rolling(window).sum()
    total = positive + negative
    return (100 * positive / total.where(total > 0)).mask(total == 0, 50)


def volume_sma(frame, period=20):
    """Simple average of the last period complete volume observations."""
    return _volume(frame).rolling(min(period, len(frame) + 1)).mean()
