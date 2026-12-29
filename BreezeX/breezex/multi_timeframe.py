"""Local aggregation of one instrument's intraday candles in IST."""
from . import trading_calendar as calendar
from .exceptions import ValidationError, InvalidTimeframeError
from .live_candles import timeframe


def _times(values):
    import pandas as pd
    try:
        times = pd.DatetimeIndex(pd.to_datetime(values))
    except (TypeError, ValueError, OverflowError):
        raise ValidationError("Invalid candle times.") from None
    if times.hasnans:
        raise ValidationError("Missing candle times.")
    if times.tz is not None:
        times = times.tz_convert(calendar.IST).tz_localize(None)
    return times


def aggregate(frame, targets, source_timeframe, completed_only, segment, index_expiry, *, as_of=None, cas=False):
    import pandas as pd
    base = timeframe(source_timeframe)
    if base == 1440 or segment not in ("NSE", "NFO") or type(completed_only) is not bool:
        raise ValidationError("Use intraday sources, NSE or NFO, and boolean completed_only.")
    if not isinstance(targets, (list, tuple)) or not targets:
        raise ValidationError("Provide a nonempty list or tuple of timeframes.")
    sizes = [timeframe(t) for t in targets]
    if len(set(sizes)) != len(sizes) or any(n != 1440 and n % base for n in sizes):
        raise InvalidTimeframeError("Use distinct multiples of the source timeframe or DAY.")
    if index_expiry is not None:
        index_expiry = _times([index_expiry])[0].date()
    if "timestamp" not in frame and not isinstance(frame.index, pd.DatetimeIndex):
        raise ValidationError("Supply timestamp or a DatetimeIndex.")
    frame.index = _times(frame.get("timestamp", frame.index))
    if "volume" not in frame:
        frame["volume"] = float("nan")
    prices = frame[["open", "high", "low", "close"]]
    if ((frame.high < prices.max(axis=1)) | (frame.low > prices.min(axis=1)) | (frame.volume < 0)).any():
        raise ValidationError("Invalid OHLC range or negative volume.")
    frame["_valid"] = prices.notna().all(axis=1)
    frame["_closed"] = True
    for key in ("is_closed", "is_complete", "is_partial"):
        if key in frame and len(frame):
            if not pd.api.types.is_bool_dtype(frame[key]) or frame[key].isna().any():
                raise ValidationError(f"Expected boolean {key} flags.")
            if key == "is_closed":
                frame["_closed"] = frame[key]
            frame["_valid"] &= ~frame[key] if key == "is_partial" else frame[key]
    if "candle_end" in frame:
        frame["_end"] = _times(frame.candle_end)
    unit = pd.Timedelta(minutes=base)
    now = pd.Timestamp(calendar._now() if as_of is None else as_of).tz_localize(None)
    outputs = {key: [] for key in targets}
    for day, bars in frame.groupby(frame.index.normalize()):
        date = day.date()
        start = pd.Timestamp.combine(date, calendar.session_open(date))
        stop = pd.Timestamp.combine(date, calendar.session_close(date, segment, index_expiry, cas))
        offsets = bars.index - start
        if (bars.index < start).any() or (bars.index >= stop).any() or (offsets % unit != pd.Timedelta(0)).any():
            raise ValidationError("Source candle outside the session or off the source timeframe grid.")
        if "_end" in bars and not (bars._end == (bars.index + unit).where(bars.index + unit < stop, stop)).all():
            raise ValidationError("Source candle_end disagrees with source timeframe or session.")
        for key, minutes in zip(targets, sizes):
            step = pd.Timedelta(minutes=minutes)
            labels = start + (offsets // step) * step
            groups = bars.groupby(labels)
            result = groups.agg({"open": "first", "high": "max", "low": "min", "close": "last"})
            counts = groups.size()
            result["volume"] = groups.volume.sum().where(groups.volume.count() == counts)
            if "open_interest" in bars:
                result["open_interest"] = groups.open_interest.nth(-1).to_numpy()
            ends = (result.index + step).where(result.index + step < stop, stop)
            result["candle_end"] = ends
            result["source_count"] = counts
            result["expected_count"] = (ends - result.index).ceil(f"{base}min") // unit
            result["is_short"] = (minutes != 1440) & (ends - result.index < step)
            result["is_closed"] = (ends <= now) & groups["_closed"].all()
            result["is_complete"] = (result.is_closed & groups["_valid"].all()
                                     & counts.eq(result.expected_count))
            outputs[key].append(result.loc[result.is_complete] if completed_only else result)
    columns = ["timestamp", "open", "high", "low", "close", "volume"]
    if "open_interest" in frame:
        columns.append("open_interest")
    columns.extend(["candle_end", "source_count", "expected_count", "is_short", "is_closed", "is_complete"])
    return {key: pd.concat(parts).rename_axis("timestamp").reset_index() if parts
            else pd.DataFrame(columns=columns) for key, parts in outputs.items()}
