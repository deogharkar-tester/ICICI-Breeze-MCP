"""Completed and forming candle signal evaluation for registered PAPER strategies."""
from collections.abc import Mapping
from copy import deepcopy
from datetime import timedelta

from .exceptions import ValidationError
from .indicators import _prepare
from .live_candles import timeframe
from .multi_timeframe import _times, aggregate


def validate_frames(base, frames):
    if not isinstance(frames, Mapping) or not frames:
        raise ValidationError("Supply a nonempty timeframe to indicators mapping.")
    minutes = timeframe(base)
    normalized = {}
    for label, specs in frames.items():
        size = timeframe(label)
        if size <= minutes or size == 1440 or size % minutes or size in normalized:
            raise ValidationError("Use distinct higher intraday multiples of the strategy interval.")
        normalized[size] = specs
    return normalized


def rules_snapshot(engine, indicators, entry, exit, base, timeframes):
    """Check names, parameters and condition references before replacing a rule set."""
    import pandas as pd
    if indicators is not None and (not isinstance(indicators, Mapping) or not indicators):
        raise ValidationError("Use a nonempty indicator mapping or omit indicators.")
    rules = deepcopy(dict(indicators=indicators, entry=entry, exit=exit))
    sample = pd.DataFrame(dict(timestamp=pd.date_range("2026-01-05 09:15", periods=3, freq="min"),
                               open=10., high=11., low=9., close=10., volume=100))
    if timeframes is not None:
        rules["timeframes"] = deepcopy(validate_frames(base, timeframes))
    _calculate(engine, sample, rules)
    return rules


def _calculate(engine, bars, rules, frames=None, decisions=None):
    values = engine.calculate_indicators(bars, rules["indicators"]) if rules["indicators"] else bars
    for size, specs in rules.get("timeframes", {}).items():
        source = bars if frames is None else frames[size]
        calculated = engine.calculate_indicators(source, specs)
        extra = calculated[[c for c in calculated if c not in source]].add_prefix(f"TF{size}_")
        if frames is not None:
            # Match each decision independently, including the previous row of a crossover.
            extra.index = source.candle_end
            extra = extra.reindex(decisions, method="ffill")
            extra.index = bars.index
        values = values.join(extra)
    return values, engine.generate_signal(values, rules["entry"], rules["exit"])


def evaluate(engine, record, candles, when, *, tick=None):
    import pandas as pd
    definition = record.definition
    config = definition.config
    minutes = timeframe(config.timeframe)
    event = dict(name=definition.name, symbol=definition.symbol, timeframe=config.timeframe,
                 signal="HOLD", reason="NO_DATA", candle_end=None, values={})
    if not isinstance(candles, pd.DataFrame):
        raise ValidationError("Supply a candle DataFrame.")
    if (candles.attrs.get("trading_symbol", definition.symbol) != definition.symbol or
            candles.attrs.get("timeframe_minutes", minutes) != minutes):
        raise ValidationError("Candle symbol or interval does not match the strategy.")
    if candles.empty:
        return event
    bars = _prepare(candles, False)
    if not {"timestamp", "candle_end", "close", "is_closed"} <= set(bars):
        raise ValidationError("Supply timestamp, candle_end, close and is_closed columns.")
    for key in ("is_closed", "is_partial", "is_complete", "is_short"):
        if key in bars and (not pd.api.types.is_bool_dtype(bars[key]) or bars[key].isna().any()):
            raise ValidationError(f"Supply boolean {key} values.")
    bars["timestamp"] = _times(bars.timestamp)
    ends = _times(bars.candle_end)
    bars["candle_end"] = ends
    if (not ends.is_unique or not ends.is_monotonic_increasing or
            (ends <= bars.timestamp).any() or (ends - bars.timestamp > timedelta(minutes=minutes)).any()
            or (ends[:-1] > pd.DatetimeIndex(bars.timestamp.iloc[1:])).any()):
        raise ValidationError("Invalid or overlapping candle intervals.")
    if minutes != 1440:
        short = (ends - bars.timestamp) < timedelta(minutes=minutes)
        if (short & ~bars.get("is_short", pd.Series(False, index=bars.index))).any():
            raise ValidationError("Candle duration does not match the strategy timeframe.")
    now = when.replace(tzinfo=None)
    if tick is None:
        bars = bars.loc[ends <= now].reset_index(drop=True)
    else:
        # Use the current candle once, with its provisional close. Never append a synthetic bar.
        stamp = tick["last_trade_time"].replace(tzinfo=None)
        current = bars.iloc[-1]
        if (current.is_closed or not current.timestamp <= stamp <= now < current.candle_end
                or current.close != tick["ltp"]):
            return dict(event, reason="INCOMPLETE")
        expected = (stamp - current.timestamp) // timedelta(minutes=1) + 1
        if current.get("is_partial", False):
            # A forming multi-minute bucket lacks future minutes by construction.
            # Do not accept a gap in the elapsed minutes or an incomplete full bucket.
            if (current.get("observed_minutes", 0) != expected or
                    current.candle_end - current.timestamp <= timedelta(minutes=expected)):
                return dict(event, reason="INCOMPLETE")
        event.update(ltp=tick["ltp"], last_trade_time=tick["last_trade_time"])
    if bars.empty:
        return event
    end = bars.candle_end.iat[-1]
    event["candle_end"] = end
    if (now - end).total_seconds() > config.max_age_seconds:
        return dict(event, reason="STALE_CANDLE")
    valid = bars.is_closed & bars.get("is_complete", True)
    if "is_partial" in bars:
        valid &= ~bars.is_partial
    if tick is not None:
        valid.iat[-1] = True
    if "timeframes" in record.rules:
        prices = ["open", "high", "low", "close"]
        if not set(prices) <= set(bars):
            raise ValidationError("Multi-timeframe strategies require OHLC candles.")
        valid &= bars[prices].notna().all(axis=1)
    if not valid.iat[-1]:
        return dict(event, reason="INCOMPLETE")
    # A partial bar or an intraday gap breaks the indicator history.
    previous = bars.candle_end.shift()
    gap = (bars.timestamp.dt.normalize() == previous.dt.normalize()) & (bars.timestamp != previous)
    breaks = gap | ~valid.shift(fill_value=True)
    start = int(breaks[breaks].index[-1]) if breaks.any() else 0
    bars = bars.iloc[start:].reset_index(drop=True)
    if len(bars) <= config.warmup_bars:
        return dict(event, reason="WARMUP")
    frames = decisions = None
    if "timeframes" in record.rules:
        decisions = bars.candle_end.copy()
        if tick is not None:
            decisions.iat[-1] = stamp
        frames = aggregate(bars.copy(), list(record.rules["timeframes"]), minutes, True,
                           "NFO" if definition.exchange == "NFO" else "NSE",
                           definition.index_expiry, as_of=decisions.iat[-1], cas=definition.cas)
        if any(frame.empty for frame in frames.values()):
            return dict(event, reason="WARMUP")
        event["timeframe_ends"] = {size: frame.candle_end.iat[-1] for size, frame in frames.items()}
    values, signals = _calculate(engine, bars, record.rules, frames, decisions)
    event["values"] = {col: values[col].iat[-1] for col in values if col not in bars}
    signal = signals.iat[-1]
    if pd.isna(signal):
        return dict(event, reason="WARMUP")
    return dict(event, signal=signal, reason="EVALUATED")
