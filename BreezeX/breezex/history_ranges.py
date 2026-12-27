"""Plan inclusive history windows and audit native candles before resampling."""
from datetime import timedelta
from math import isfinite

from . import trading_calendar as cal
from .exceptions import IncompleteHistoryError, InvalidResponseError

FIELDS = ["open", "high", "low", "close", "volume"]


def windows(days, base):
    # At most 390 scheduled minutes per session. Keep requests below 1000 rows.
    width = {1: 2, 5: 10, 1440: 365}[base]
    first = 0
    while first < len(days):
        last = first
        stop = days[first] + timedelta(days=width)
        while last + 1 < len(days) and days[last + 1] < stop:
            last += 1
        yield days[first], days[last]
        if last == len(days) - 1:
            break
        # Repeat the boundary session only if the next window can advance.
        first = last if last > first and days[last + 1] - days[last] < timedelta(days=width) else last + 1


def parse_batch(batch, first, last, segment, expiry, daily):
    import pandas as pd
    if not isinstance(batch, list) or not all(isinstance(row, dict) for row in batch):
        raise InvalidResponseError("Invalid candle response.")
    if len(batch) >= 1000:
        raise IncompleteHistoryError("Possible truncated Breeze history.")
    if not batch:
        return pd.DataFrame(columns=FIELDS, index=pd.DatetimeIndex([], name="timestamp"))
    try:
        frame = pd.DataFrame(batch)
        stamps = pd.to_datetime(frame.pop("datetime"), format="mixed", errors="raise")
        if stamps.isna().any():
            raise ValueError
        if stamps.dt.tz is not None:
            stamps = stamps.dt.tz_convert(cal.IST).dt.tz_localize(None)
        frame.index = pd.DatetimeIndex(stamps, name="timestamp")
        frame = frame.sort_index().loc[str(first):str(last)]
        dates = frame.index.normalize()
        closed = [day for day in dates.unique() if not cal.cache_day(day.date())]
        frame = frame.loc[~dates.isin(closed)]
        if not daily:
            pieces = [bars.between_time(cal.session_open(day), cal.session_close(day, segment, expiry),
                                        inclusive="left")
                      for day, bars in frame.groupby(frame.index.date)]
            if pieces:
                frame = pd.concat(pieces)
        fields = FIELDS + (["open_interest"] if "open_interest" in frame else [])
        frame = frame[fields].apply(pd.to_numeric)
        if not all(frame[col].map(isfinite).all() for col in FIELDS):
            raise ValueError
        return frame
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        raise InvalidResponseError("Cannot parse Breeze candles.") from None


def merge(parts):
    import pandas as pd
    nonempty = [part for part in parts if not part.empty]
    if not nonempty:
        return pd.DataFrame(columns=FIELDS, index=pd.DatetimeIndex([], name="timestamp")), 0
    data = pd.concat(nonempty).sort_index()
    repeated = data.index.duplicated(keep=False)
    if repeated.any():
        counts = data[repeated].groupby(level=0).nunique()
        if (counts > 1).any().any():
            raise IncompleteHistoryError("Conflicting candles for the same timestamp.")
        original = len(data)
        data = data.groupby(level=0).last()
        return data, original - len(data)
    return data, 0


def audit(data, days, base, segment, expiry, now):
    import pandas as pd
    gaps = {}
    observed = data.index.normalize() if base == 1440 else data.index
    for day in days:
        if day > now.date():
            break
        close = pd.Timestamp.combine(day, cal.session_close(day, segment, expiry))
        if base == 1440:
            if close <= now and pd.Timestamp(day) not in observed:
                gaps[str(day)] = 1
            continue
        opening = pd.Timestamp.combine(day, cal.session_open(day))
        step = pd.Timedelta(minutes=base)
        expected = pd.date_range(opening, close, freq=step, inclusive="left")
        if close > now:
            expected = expected[expected + step <= now]
        missing = (observed.get_indexer(expected) == -1).sum()
        if missing:
            gaps[str(day)] = int(missing)
    return gaps
