"""Candle retrieval and aggregation in Indian market time."""
from . import api, expired, history_ranges as ranges, trading_calendar as calendar
from .trading_calendar import cache_day, session_open, session_close
from .symbol_mapper import tables
from .history_cache import HistoryCache
from .exceptions import (InvalidDateRangeError, InvalidTimeframeError, InvalidContractError,
                         IncompleteHistoryError, BreezeXError, ValidationError,
                         InvalidExpiryError, MarketDataUnavailableError)


class HistoricalDataMixin:
    def get_historical_data(self, tradingsymbol, exchange, timeframe, **contract):
        import pandas as pd
        today = calendar._now().date()
        days = 365 if str(timeframe).upper() in ("DAY", "1DAY", "D") else 7
        return self.get_long_term_historical_data(tradingsymbol, exchange, timeframe,
                                                  today - pd.Timedelta(days=days), today, **contract)

    def get_long_term_historical_data(self, tradingsymbol, exchange, timeframe, from_date, to_date, *,
                                      strict=False, completed_only=False, include_quality=False,
                                      use_cache=False, refresh_cache=False, **contract):
        """Inclusive dates, regular NSE session. Timestamps are naive IST candle opens."""
        return self._history(self._contract(tradingsymbol, **contract), exchange, timeframe,
                             from_date, to_date, strict, completed_only, include_quality,
                             use_cache, refresh_cache, verified=False)

    def get_expired_historical_data(self, tradingsymbol, timeframe, from_date, to_date, *,
                                    expiry=None, side=None, strike=None, strict=False,
                                    completed_only=False, include_quality=False,
                                    use_cache=False, refresh_cache=False):
        """Fetch a single expired NFO contract by dated symbol or explicit fields."""
        args = expired.resolve(self, tradingsymbol, expiry, side, strike)
        frame = self._history(args, "NFO", timeframe, from_date, to_date, strict,
                              completed_only, include_quality, use_cache, refresh_cache, verified=True)
        frame.attrs["contract"] = api.contract(**args)
        return frame

    def _history(self, args, exchange, timeframe, from_date, to_date, strict, completed_only,
                 include_quality, use_cache, refresh_cache, *, verified):
        import pandas as pd
        if any(type(flag) is not bool for flag in (strict, completed_only, include_quality, use_cache, refresh_cache)):
            raise ValidationError("History flags must be boolean.")
        if not isinstance(exchange, str) or exchange.upper() not in (("NSE", "INDEX") if args["product"] == "cash" else ("NFO",)):
            raise InvalidContractError("Use NSE/INDEX for cash or NFO with an expiry for derivatives")
        tf = str(timeframe).upper()
        daily = tf in ("DAY", "D", "1DAY")
        value = tf.removesuffix("MINUTE")
        if not daily and (not value.isdecimal() or len(value) > 3):
            raise InvalidTimeframeError("Use 1–375 minutes or DAY.")
        minutes = 1440 if daily else int(value)
        if not daily and not 1 <= minutes <= 375:
            raise InvalidTimeframeError("Use 1–375 minutes or DAY")
        # Native 30-minute bars can include prices beyond a shortened final bucket.
        base = 1440 if daily else (5 if minutes % 5 == 0 else 1)
        interval = "1day" if daily else f"{base}minute"
        try:
            start, end = [pd.Timestamp(d).normalize().tz_localize("Asia/Kolkata") for d in (from_date, to_date)]
        except (ValueError, TypeError, OverflowError, AttributeError):
            raise InvalidDateRangeError("Use YYYY-MM-DD history dates.") from None
        if pd.isna(start) or pd.isna(end) or start > end:
            raise InvalidDateRangeError("Supply ordered history dates.")
        segment = "NFO" if args["product"] != "cash" else "NSE"
        index_expiry = None
        if segment == "NFO":
            indices = tables(self._instrument_dir)[2]
            if args["symbol"] == "NIFTY" or any(args["symbol"] in codes for codes in indices.values()):
                index_expiry = args["expiry"]
        if verified:
            now = calendar._now()
            expiry = args["expiry"]
            if expiry == now.date() and now.time() < session_close(expiry, segment, index_expiry):
                raise InvalidExpiryError("The expiry session has not closed yet.")
            if end.date() > expiry:
                raise InvalidDateRangeError("Expired history must end on or before expiry.")
        days = [day.date() for day in pd.date_range(start, end)
                if cache_day(day.date()) and (not args["expiry"] or day.date() <= args["expiry"])]
        # Freeze the evaluation cutoff before fetching any window.
        cutoff = pd.Timestamp(calendar._now()).tz_localize(None)

        def aggregate(frame):
            return _aggregate(frame, base, minutes, segment, index_expiry, cutoff,
                              completed_only, include_quality, strict)

        parts = []
        requests = 0
        fetched = set()
        cache = None
        if use_cache or refresh_cache:
            root = self._instrument_dir / "verified-nfo" if verified else self._instrument_dir
            cache = HistoryCache(root, args, base, segment, index_expiry, cutoff, refresh_cache)
            plan = cache.plan(days)
        else:
            plan = ((a, b, None, False) for a, b in ranges.windows(days, base))
        for first, last, cached, full in plan:
            if full:
                parts.append(cached)
                continue
            begin = pd.Timestamp(first, tz="Asia/Kolkata")
            finish = pd.Timestamp(last, tz="Asia/Kolkata")
            if daily:
                finish += pd.Timedelta(days=1)
            else:
                opening = session_open(first)
                closing = session_close(last, segment, index_expiry)
                begin = begin.replace(hour=opening.hour, minute=opening.minute)
                finish = finish.replace(hour=closing.hour, minute=closing.minute)
            if cached is not None:
                resume = cached.index[-1] + pd.Timedelta(minutes=base)
                begin = resume.tz_localize("Asia/Kolkata")
            try:
                requests += 1
                batch = self._call(api.history, interval=interval, start=begin,
                                   end=finish - pd.Timedelta(seconds=1), **args)["data"]
                if verified:
                    expired.verify(batch, args)
                part = ranges.parse_batch(batch, first, last, segment, index_expiry, daily)
                if cached is not None:
                    part = pd.concat([cached, part.loc[part.index >= resume]])
                # Validate now so a failed window never enters the resumable prefix.
                ranges.merge([parts[-1], part] if parts else [part])
                parts.append(part)
                if cache:
                    fetched.update(part.index.date)
            except BreezeXError as exc:
                exc.resume_from = first.isoformat()
                prefix = ranges.merge(parts)[0]
                prefix = prefix.loc[prefix.index < pd.Timestamp(first)]
                if cache:
                    cache.save(prefix, fetched)
                exc.partial_data = aggregate(prefix)
                raise

        data, duplicates = ranges.merge(parts)
        gaps = ranges.audit(data, days, base, segment, index_expiry, cutoff)
        result = aggregate(data)
        result.attrs["history"] = dict(requests=requests, duplicates_removed=duplicates,
                                       interval=interval, missing_by_date=gaps)
        if cache:
            cache.save(data, fetched)
            result.attrs["history"]["cache"] = cache.stats
        if strict and gaps:
            raise IncompleteHistoryError(f"Missing {sum(gaps.values())} {interval} candles starting {next(iter(gaps))}.")
        if verified and result.empty:
            raise MarketDataUnavailableError("No usable candles for this expired contract and range.")
        return result


def _aggregate(data, base, minutes, segment, expiry, cutoff, completed_only, include_quality, strict):
    """Build each session independently, counting distinct native slots before filtering."""
    import pandas as pd
    from .exceptions import InvalidResponseError

    quality = ["candle_end", "source_count", "expected_count", "is_short", "is_closed", "is_complete"]
    if data.empty:
        return data.reset_index().reindex(columns=["timestamp", *data.columns,
                                                  *(quality if include_quality else [])])
    invalid = ((data.high < data[["open", "close", "low"]].max(axis=1)) |
               (data.low > data[["open", "close"]].min(axis=1)) | (data.volume < 0))
    if strict and invalid.any():
        raise InvalidResponseError("Invalid source OHLC range or negative volume.")
    if not (include_quality or completed_only or strict) and base == minutes:
        return data.reset_index()

    agg = dict(open="first", high="max", low="min", close="last", volume="sum")
    sessions = []
    step = pd.Timedelta(minutes=minutes)
    unit = pd.Timedelta(minutes=base)
    for day, bars in data.groupby(data.index.normalize()):
        origin = pd.Timestamp.combine(day.date(), session_open(day.date()))
        close = pd.Timestamp.combine(day.date(), session_close(day.date(), segment, expiry))
        daily = base == 1440
        bad = invalid.loc[bars.index]
        if daily:
            if len(bars) != 1:
                raise InvalidResponseError("Multiple daily candles for one session.")
            labels = bars.index
        else:
            offsets = bars.index - origin
            off_grid = offsets % unit != pd.Timedelta(0)
            if strict and off_grid.any():
                raise InvalidResponseError("Source candle is off the session grid.")
            bad = bad | off_grid
            labels = origin + (offsets // step) * step
        grouped = bars.groupby(labels)
        if base == minutes:
            result = bars.copy()
            counts = pd.Series(1, index=bars.index)
            valid = ~bad
        else:
            result = grouped.agg(agg)
            if "open_interest" in bars:
                result["open_interest"] = grouped["open_interest"].nth(-1).to_numpy()
            counts = grouped.size()
            valid = ~bad.groupby(labels).any()
        if include_quality or completed_only:
            end = pd.Series(close, index=result.index)
            if not daily:
                end = end.clip(upper=pd.Series(result.index + step, index=result.index))
            expected = ((end - result.index).dt.ceil(f"{base}min") // unit
                        if not daily else pd.Series(1, index=result.index))
            closed = end <= cutoff
            complete = closed & valid & counts.eq(expected)
            if include_quality:
                result["candle_end"] = end
                result["source_count"] = counts
                result["expected_count"] = expected
                result["is_short"] = False if daily else (end - result.index < step)
                result["is_closed"] = closed
                result["is_complete"] = complete
            if completed_only:
                result = result.loc[complete]
        sessions.append(result)
    return pd.concat(sessions).rename_axis("timestamp").reset_index()
