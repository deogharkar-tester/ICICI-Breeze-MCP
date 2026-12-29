"""Validate historical candle opens on the BreezeX exchange session grid."""
import csv
from dataclasses import asdict
from pathlib import Path

from .. import trading_calendar as calendar
from ..exceptions import ValidationError
from ..indicators import _numeric
from ..live_candles import timeframe as parse_timeframe
from ..multi_timeframe import _times


def _options(warmup_bars, strict):
    if type(strict) is not bool or type(warmup_bars) is not int or warmup_bars < 0:
        raise ValidationError("Use boolean strict and a nonnegative integer warmup_bars.")


def _session(timeframe, exchange, index_expiry):
    minutes = parse_timeframe(timeframe)
    if not isinstance(exchange, str) or exchange.upper() not in ("NSE", "INDEX", "NFO"):
        raise ValidationError("Use NSE, INDEX or NFO.")
    segment = "NFO" if exchange.upper() == "NFO" else "NSE"
    expiry = None if index_expiry is None else _times([index_expiry])[0].date()
    return minutes, segment, expiry


def _timestamps(values):
    import pandas as pd
    if pd.api.types.is_numeric_dtype(values):
        raise ValidationError("Use explicit date or datetime values.")
    if pd.api.types.is_string_dtype(values):
        try:
            values = pd.to_datetime(values, format="ISO8601", errors="raise")
        except (ValueError, TypeError, OverflowError):
            raise ValidationError("Use ISO candle dates or timestamps.") from None
    return _times(values)


def _inspect(data, timeframe, exchange, index_expiry):
    import pandas as pd
    minutes, segment, expiry = _session(timeframe, exchange, index_expiry)
    if not isinstance(data, pd.DataFrame) or data.empty:
        raise ValidationError("Supply a nonempty candle DataFrame.")
    df = data.copy()
    if not all(isinstance(k, str) and k.strip() for k in df.columns):
        raise ValidationError("Use nonempty candle column names.")
    df.columns = [k.strip().lower() for k in df.columns]
    df = df.rename(columns={"datetime": "timestamp", "date": "timestamp"})
    if not df.columns.is_unique:
        raise ValidationError("Duplicate candle column names.")
    if "timestamp" not in df and not isinstance(df.index, pd.DatetimeIndex):
        raise ValidationError("Supply a timestamp column or DatetimeIndex.")
    times = df.get("timestamp", df.index)
    df = df.reset_index(drop=True)
    df = df.drop(columns="timestamp", errors="ignore")
    df.insert(0, "timestamp", _timestamps(times))
    for key in ("open", "high", "low", "close", "volume", "open_interest"):
        if key not in df:
            if key in ("volume", "open_interest"):
                continue
            raise ValidationError(f"Missing {key} column.")
        df[key] = _numeric(df[key])
        if key in ("volume", "open_interest"):
            if (df[key] < 0).any():
                raise ValidationError(f"Negative {key}.")
        elif df[key].isna().any():
            raise ValidationError(f"Missing {key} values.")
    if ((df.high < df.low) | (df.open < df.low) | (df.open > df.high)
            | (df.close < df.low) | (df.close > df.high)).any():
        raise ValidationError("Invalid candle OHLC range.")
    for key in ("symbol", "tradingsymbol", "trading_symbol"):
        if key in df and df[key].nunique(dropna=False) != 1:
            raise ValidationError("Load one instrument at a time.")
    for key in ("is_closed", "is_complete", "is_partial"):
        if key not in df:
            continue
        expected_flag = key != "is_partial"
        if (not pd.api.types.is_bool_dtype(df[key]) or df[key].isna().any()
                or not df[key].eq(expected_flag).all()):
            raise ValidationError(f"Only complete historical candles are supported. Check {key}.")
    daily = minutes == 1440
    if daily:
        df["timestamp"] = df.timestamp.dt.normalize()
    ordered = df.timestamp.is_monotonic_increasing
    df = df.sort_values("timestamp", kind="stable").reset_index(drop=True)
    observed = pd.DatetimeIndex(df.timestamp)
    duplicates = int(observed.duplicated().sum())
    first, last = observed[0], observed[-1]
    step = pd.Timedelta(minutes=minutes)
    gaps = {}
    now = pd.Timestamp(calendar._now()).tz_localize(None)
    if last > now:
        raise ValidationError("Future candle timestamp.")
    expected, endings = [], []
    for day in pd.date_range(first.normalize(), last.normalize()):
        date = day.date()
        if not calendar.cache_day(date):
            continue
        opening = pd.Timestamp.combine(date, calendar.session_open(date))
        closing = pd.Timestamp.combine(date, calendar.session_close(date, segment, expiry))
        slots = (pd.DatetimeIndex([day]) if daily else
                 pd.date_range(opening, closing, freq=step, inclusive="left"))
        slots = slots[(slots >= first) & (slots <= last)]
        expected.append(slots)
        endings.append((slots + step).where(slots + step < closing, closing))
    if not expected:
        raise ValidationError("No scheduled trading session in the supplied range.")
    grid = expected[0].append(expected[1:])
    if not observed.isin(grid).all():
        raise ValidationError("Candle outside a trading session or off the timeframe grid.")
    missing = grid.difference(observed)
    for day, count in missing.normalize().value_counts(sort=False).items():
        gaps[str(day.date())] = int(count)
    ends = endings[0].append(endings[1:]).take(grid.get_indexer(observed))
    if (ends > now).any():
        raise ValidationError("A candle has not closed yet.")
    if "candle_end" in df and not (_timestamps(df.candle_end) == ends).all():
        raise ValidationError("Candle end disagrees with timeframe or exchange.")
    df["candle_end"] = ends
    df["is_closed"] = df["is_complete"] = True
    df.attrs["replay_session"] = (segment, expiry)
    report = dict(valid=ordered and not duplicates and not gaps, rows=len(df),
                  timeframe_minutes=minutes, ordered=bool(ordered), duplicates=duplicates,
                  missing=len(missing), missing_by_date=gaps,
                  weekday_only_years=[y for y in range(first.year, last.year + 1)
                                      if y not in calendar._HOLIDAYS])
    return df, report


class BacktestDataMixin:
    @property
    def backtest_data(self):
        """Return a private copy of the last successful load, or None."""
        with self._lock:
            return None if self._data is None else self._data.copy()

    def validate_backtest_data(self, data, timeframe=1, *, exchange="NSE", index_expiry=None):
        """Report sequence defects. Malformed or incomplete bars raise ValidationError."""
        return _inspect(data, timeframe, exchange, index_expiry)[1]

    def prepare_backtest_data(self, data, timeframe=1, *, exchange="NSE", index_expiry=None,
                              warmup_bars=0, strict=True):
        """Sort, validate and retain candles. Mark the leading warm-up rows."""
        return self._prepare(data, timeframe, exchange, index_expiry, warmup_bars, strict, None)

    def _prepare(self, data, timeframe, exchange, index_expiry, warmup_bars, strict, contract):
        _options(warmup_bars, strict)
        frame, report = _inspect(data, timeframe, exchange, index_expiry)
        frame.attrs.pop("contract", None)
        if contract:
            for key in ("expiry", "expiry_date", "strike", "strike_price", "right", "instrument"):
                if key in frame and frame[key].nunique(dropna=False) != 1:
                    raise ValidationError("Supply candles for a single derivative contract.")
            for key in ("expiry", "expiry_date"):
                if key in frame and _times([frame[key].iat[0]])[0].date() != contract.expiry:
                    raise ValidationError("Candle expiry differs from the contract.")
            for key in ("strike", "strike_price"):
                if key in frame and contract.strike is not None:
                    if _numeric(frame[key]).iat[0] != float(contract.strike):
                        raise ValidationError("Candle strike differs from the contract.")
            if "right" in frame and contract.strike is not None:
                right = str(frame.right.iat[0]).strip().upper()
                if {"CALL": "CE", "PUT": "PE"}.get(right, right) != contract.instrument:
                    raise ValidationError("Option right differs from the contract.")
            if frame.timestamp.max().date() > contract.expiry:
                raise ValidationError("Contract candles extend beyond expiry.")
            frame.attrs["contract"] = asdict(contract)
        if report["duplicates"]:
            raise ValidationError("Duplicate candle timestamps.")
        if strict and report["missing"]:
            raise ValidationError(f"Missing {report['missing']} expected candles.")
        if warmup_bars >= len(frame):
            raise ValidationError("Keep at least one candle after warm-up.")
        frame["is_warmup"] = frame.index < warmup_bars
        frame.attrs["validation"] = report
        with self._lock:
            self._data = frame.copy()
            self._contract = contract
            self._reset(self._config)
        return frame

    def load_csv(self, path, timeframe=1, **options):
        """Load a local CSV file and apply the same preparation as a DataFrame."""
        import pandas as pd
        try:
            with Path(path).expanduser().open(encoding="utf-8-sig", newline="") as stream:
                header = next(csv.reader(stream))
                if len(header) != len(set(header)):
                    raise ValidationError("Duplicate CSV headers.")
                stream.seek(0)
                data = pd.read_csv(stream)
        except (OSError, TypeError, ValueError, StopIteration, csv.Error) as exc:
            raise ValidationError("Cannot read local candle CSV.") from exc
        return self.prepare_backtest_data(data, timeframe, **options)

    def load_historical_data(self, symbol, exchange, timeframe, from_date, to_date, *,
                             client, warmup_bars=0, strict=True, use_cache=True,
                             refresh_cache=False, index_expiry=None, **contract):
        """Fetch history only through the explicitly supplied BreezeX client."""
        _options(warmup_bars, strict)
        _session(timeframe, exchange, index_expiry)
        if type(use_cache) is not bool or type(refresh_cache) is not bool:
            raise ValidationError("Use boolean cache flags.")
        if {"completed_only", "include_quality"} & contract.keys():
            raise ValidationError("Backtest history requires completed candles and quality flags.")
        fetch = getattr(client, "get_long_term_historical_data", None)
        if not callable(fetch):
            raise ValidationError("Supply a BreezeX history client.")
        data = fetch(symbol, exchange, timeframe, from_date, to_date, strict=strict,
                     completed_only=True, include_quality=True, use_cache=use_cache,
                     refresh_cache=refresh_cache, **contract)
        return self.prepare_backtest_data(data, timeframe, exchange=exchange, index_expiry=index_expiry,
                                          warmup_bars=warmup_bars, strict=strict)
