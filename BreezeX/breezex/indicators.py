"""Local, index-aligned indicator calculations on chronological candle frames."""
from collections.abc import Mapping
from functools import partial
from inspect import signature
from numbers import Integral, Real
from math import isfinite
import re
from threading import RLock

from .exceptions import ValidationError
from .indicator_cache import IndicatorCache
from .smoothing import _seeded_ema
from . import advanced_indicators, levels, multi_timeframe, patterns, price_action, trend, volatility_indicators, volume_indicators


def _name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", value.strip()):
        raise ValidationError("Use an indicator name with letters, digits and underscores.")
    return value.strip().upper()


def _hl2(frame):
    return (frame.high + frame.low) / 2


def _hlc3(frame):
    return (frame.high + frame.low + frame.close) / 3


def _change(frame, period=1):
    return frame.close.diff(min(period, len(frame) + 1))


def _source(frame, source, kind):
    column = _name(source).lower()
    if column not in frame:
        raise ValidationError(f"{kind} requires column {column}.")
    return _numeric(frame[column])


def _moving_average(kind, frame, period=20, source="close"):
    import pandas as pd
    values = _source(frame, source, kind)
    if period == 1:
        return values
    stages = {"DEMA": 2, "TEMA": 3}.get(kind, 1)
    if len(values) < 1 + stages * (period - 1):
        return pd.Series(float("nan"), index=values.index, dtype="float64")
    if kind == "SMA":
        return values.rolling(period).mean()
    if kind == "WMA":
        weights = pd.Series(range(1, period + 1), dtype="float64").to_numpy()
        weights = weights / weights.sum()
        import numpy as np
        output = np.full(len(values), np.nan)
        output[period-1:] = np.correlate(values.to_numpy(), weights, mode="valid")
        return pd.Series(output, index=values.index)
    first = _seeded_ema(values, period)
    if kind == "EMA":
        return first
    second = _seeded_ema(first, period)
    if kind == "DEMA":
        return 2 * first - second
    return 3 * (first - second) + _seeded_ema(second, period)


def _period(value):
    if isinstance(value, bool) or not isinstance(value, Integral) or value < 1:
        raise ValidationError("Use a positive integer period.")
    return int(value)


def _rsi(frame, period=14, source="close"):
    change = _source(frame, source, "RSI").diff()
    gain = _seeded_ema(change.clip(lower=0), period, wilder=True)
    loss = _seeded_ema((-change).clip(lower=0), period, wilder=True)
    total = gain + loss
    return (100 * gain / total.where(total != 0)).mask(total == 0, 50)


def _macd(frame, fast_period=12, slow_period=26, signal_period=9, source="close"):
    import pandas as pd
    fast, slow, signal = map(_period, (fast_period, slow_period, signal_period))
    if fast >= slow:
        raise ValidationError("MACD fast_period must be smaller than slow_period.")
    values = _source(frame, source, "MACD")
    line = _seeded_ema(values, fast) - _seeded_ema(values, slow)
    trigger = _seeded_ema(line, signal)
    return pd.DataFrame({"MACD": line, "MACD_SIGNAL": trigger, "MACD_HIST": line - trigger})


def _stochastic(frame, period=14, smooth_k=3, smooth_d=3):
    import pandas as pd
    cap = len(frame) + 1
    window = min(period, cap)
    k, d = min(_period(smooth_k), cap), min(_period(smooth_d), cap)
    high = frame.high.rolling(window).max()
    low = frame.low.rolling(window).min()
    spread = high - low
    raw = (100 * (frame.close - low) / spread.where(spread != 0)).mask(
        (spread == 0) & frame.close.notna(), 50)
    slow_k = raw.rolling(k).mean()
    return pd.DataFrame({"STOCH_K": slow_k, "STOCH_D": slow_k.rolling(d).mean()})


def _cci(frame, period=20):
    typical = _hlc3(frame)
    window = typical.rolling(min(period, len(frame) + 1))
    deviation = window.apply(lambda x: abs(x - x.mean()).mean(), raw=True)
    flat = window.max() == window.min()
    return ((typical - window.mean()) / (0.015 * deviation.where(deviation != 0))).mask(flat, 0)


def _roc(frame, period=10, source="close"):
    values = _source(frame, source, "ROC")
    previous = values.shift(min(period, len(frame) + 1))
    return 100 * (values - previous) / previous.where(previous != 0)


def _bollinger_bands(frame, period=20, std_dev=2, source="close"):
    return volatility_indicators.bollinger(_source(frame, source, "BOLLINGER_BANDS"), period, std_dev)


def _keltner_channel(frame, period=20, atr_period=10, multiplier=2, source="close"):
    return volatility_indicators.keltner(frame, _source(frame, source, "KELTNER_CHANNEL"),
                              period, _period(atr_period), multiplier)


def _ichimoku(frame, conversion_period=9, base_period=26, span_b_period=52, displacement=26):
    return advanced_indicators.ichimoku(
        frame, _period(conversion_period), _period(base_period),
        _period(span_b_period), _period(displacement))


def _threshold(right):
    if isinstance(right, bool) or not isinstance(right, Real):
        raise ValidationError("Use a column name or finite numeric threshold.")
    try:
        b = float(right)
    except OverflowError:
        raise ValidationError("Threshold is outside the supported range.") from None
    if not isfinite(b):
        raise ValidationError("Use a finite threshold.")
    return b


def _break(up, frame, level=None, *, period=None):
    import pandas as pd
    kind = "IS_BREAKOUT" if up else "IS_BREAKDOWN"
    if level is None:
        if "high" not in frame or "low" not in frame:
            raise ValidationError(f"{kind} requires high and low for range detection.")
        for column in ("high", "low"):
            frame[column] = _numeric(frame[column])
        return price_action.range_breakout(frame, 20 if period is None else period)["BREAKOUT" if up else "BREAKDOWN"]
    if period is not None:
        raise ValidationError("Use a level or a range period, not both.")
    reference = (_source(frame, level, kind).shift() if isinstance(level, str)
                 else pd.Series(_threshold(level), index=frame.index))
    return price_action.cross_level(frame.close, reference, up)


def _cross(up, frame, left, right):
    kind = "CROSSOVER" if up else "CROSSUNDER"
    a = _source(frame, left, kind)
    if isinstance(right, str):
        b = _source(frame, right, kind)
        valid = a.notna() & b.notna()
        previous = b.shift()
    else:
        b = previous = _threshold(right)
        valid = a.notna()
    if up:
        signal = (a > b) & (a.shift() <= previous)
    else:
        signal = (a < b) & (a.shift() >= previous)
    return signal.astype("boolean").where(valid & valid.shift(fill_value=False))


def _levels(kind, frame, left=2, right=2):
    return levels.calculate(frame, kind, _period(left), _period(right))


_BUILTINS = {
    "IS_BREAKOUT": (partial(_break, True), ("close",)),
    "IS_BREAKDOWN": (partial(_break, False), ("close",)),
    "RANGE_BREAKOUT": (price_action.range_breakout, ("high", "low", "close")),
    **{f"{direction}_{column.upper()}": (partial(price_action.compare, column, direction == "HIGHER"), (column,))
       for direction in ("HIGHER", "LOWER") for column in ("high", "low")},
    **{key: (partial(_levels, key), ("high", "low")) for key in (
        "SWING_HIGH", "SWING_LOW", "GET_SUPPORT", "GET_RESISTANCE", "GET_SUPPORT_RESISTANCE"
    )},
    "DETECT_PATTERNS": (partial(patterns.detect, None), patterns.OHLC),
    **{key: (partial(patterns.detect, key), patterns.OHLC) for key in patterns.NAMES},
    "CROSSOVER": (partial(_cross, True), ()),
    "CROSSUNDER": (partial(_cross, False), ()),
    "ICHIMOKU": (_ichimoku, ("high", "low", "close")),
    "DONCHIAN_CHANNEL": (advanced_indicators.donchian_channel, ("high", "low")),
    "PIVOT_POINTS": (advanced_indicators.pivot_points, ("high", "low", "close")),
    "VWAP": (volume_indicators.vwap, ("high", "low", "close", "volume")),
    "OBV": (volume_indicators.obv, ("close", "volume")),
    "MFI": (volume_indicators.mfi, ("high", "low", "close", "volume")),
    "VOLUME_SMA": (volume_indicators.volume_sma, ("volume",)),
    "ATR": (volatility_indicators.atr, ("high", "low", "close")),
    "BOLLINGER_BANDS": (_bollinger_bands, ()),
    "KELTNER_CHANNEL": (_keltner_channel, ("high", "low", "close")),
    "HL2": (_hl2, ("high", "low")),
    "HLC3": (_hlc3, ("high", "low", "close")),
    "CHANGE": (_change, ("close",)),
    "RSI": (_rsi, ()),
    "MACD": (_macd, ()),
    "STOCHASTIC": (_stochastic, ("high", "low", "close")),
    "CCI": (_cci, ("high", "low", "close")),
    "ROC": (_roc, ()),
    "SUPERTREND": (trend.supertrend, ("high", "low", "close")),
    "ADX": (trend.adx, ("high", "low", "close")),
    "PARABOLIC_SAR": (trend.parabolic_sar, ("high", "low")),
    "AROON": (trend.aroon, ("high", "low")),
    **{key: (partial(_moving_average, key), ()) for key in ("SMA", "EMA", "WMA", "DEMA", "TEMA")},
}


def _prepare(data, completed_only):
    import pandas as pd
    if not isinstance(data, pd.DataFrame) or type(completed_only) is not bool:
        raise ValidationError("Supply a candle DataFrame and a boolean completed_only.")
    if not data.index.is_unique:
        raise ValidationError("Candle index must be unique.")
    frame = data.copy()
    if any(not isinstance(c, str) or not c.strip() for c in frame.columns):
        raise ValidationError("Use nonempty string column names.")
    frame.columns = [c.strip().lower() for c in frame.columns]
    if not frame.columns.is_unique:
        raise ValidationError("Duplicate candle column names.")
    if "timestamp" in frame:
        try:
            times = pd.to_datetime(frame.timestamp, errors="raise")
        except (TypeError, ValueError, OverflowError):
            raise ValidationError("Invalid candle timestamp.") from None
    elif isinstance(frame.index, pd.DatetimeIndex):
        times = frame.index
    else:
        times = None
    if times is not None and (times.isna().any() or not times.is_unique or not times.is_monotonic_increasing):
        raise ValidationError("Supply unique candle timestamps in increasing order.")
    if completed_only:
        flags = [key for key in ("is_closed", "is_complete") if key in frame]
        if not flags:
            raise ValidationError("completed_only requires is_closed or is_complete metadata.")
        mask = pd.Series(True, index=frame.index)
        for key in flags:
            if len(frame) and (not pd.api.types.is_bool_dtype(frame[key]) or frame[key].isna().any()):
                raise ValidationError(f"Expected boolean {key} flags.")
            mask &= frame[key].astype(bool)
        frame = frame.loc[mask].copy()
    return frame


def _numeric(series, *, output=False):
    import pandas as pd
    types = pd.api.types
    if output and types.is_bool_dtype(series):
        return series.copy()
    if types.is_bool_dtype(series) or types.is_datetime64_any_dtype(series) or types.is_timedelta64_dtype(series):
        raise ValidationError("Expected numeric indicator values.")
    try:
        values = pd.to_numeric(series, errors="raise")
        if types.is_complex_dtype(values) or types.is_bool_dtype(values):
            raise ValidationError("Expected real numeric values.")
        values = values.astype("float64")
    except (TypeError, ValueError, OverflowError):
        raise ValidationError("Expected real numeric indicator values.") from None
    if values.isin([float("inf"), -float("inf")]).any():
        raise ValidationError("Infinite indicator values are unsupported.")
    return values


class IndicatorEngine:
    """Independent registry. No broker session or instrument master required."""
    def __init__(self):
        self._registry = _BUILTINS.copy()
        self._indicator_cache = IndicatorCache()
        self._lock = RLock()

    def sma(self, data, period=20, *, source="close", completed_only=False):
        """Simple moving average, aligned to the original candle index."""
        return self.calculate_indicator(data, "SMA", period=period, source=source,
                                        completed_only=completed_only)

    def ema(self, data, period=20, *, source="close", completed_only=False):
        """SMA-seeded exponential moving average, aligned to the original candle index."""
        return self.calculate_indicator(data, "EMA", period=period, source=source,
                                        completed_only=completed_only)

    def wma(self, data, period=20, *, source="close", completed_only=False):
        """Linearly weighted moving average, aligned to the original candle index."""
        return self.calculate_indicator(data, "WMA", period=period, source=source,
                                        completed_only=completed_only)

    def dema(self, data, period=20, *, source="close", completed_only=False):
        """Double exponential moving average, aligned to the original candle index."""
        return self.calculate_indicator(data, "DEMA", period=period, source=source,
                                        completed_only=completed_only)

    def tema(self, data, period=20, *, source="close", completed_only=False):
        """Triple exponential moving average, aligned to the original candle index."""
        return self.calculate_indicator(data, "TEMA", period=period, source=source,
                                        completed_only=completed_only)

    def rsi(self, data, period=14, *, source="close", completed_only=False):
        """Wilder relative strength index with a neutral value of 50 on flat data."""
        return self.calculate_indicator(data, "RSI", period=period, source=source, completed_only=completed_only)

    def macd(self, data, fast_period=12, slow_period=26, signal_period=9, *, source="close", completed_only=False):
        """Return MACD, MACD_SIGNAL and MACD_HIST using SMA-seeded EMAs."""
        return self.calculate_indicator(data, "MACD", fast_period=fast_period, slow_period=slow_period,
                                        signal_period=signal_period, source=source, completed_only=completed_only)

    def stochastic(self, data, period=14, smooth_k=3, smooth_d=3, *, completed_only=False):
        """Return STOCH_K and STOCH_D with simple-average smoothing."""
        return self.calculate_indicator(data, "STOCHASTIC", period=period, smooth_k=smooth_k,
                                        smooth_d=smooth_d, completed_only=completed_only)

    def cci(self, data, period=20, *, completed_only=False):
        """Commodity channel index using typical price and mean absolute deviation."""
        return self.calculate_indicator(data, "CCI", period=period, completed_only=completed_only)

    def roc(self, data, period=10, *, source="close", completed_only=False):
        """Percentage rate of change. A zero reference value produces NaN."""
        return self.calculate_indicator(data, "ROC", period=period, source=source, completed_only=completed_only)

    def supertrend(self, data, period=10, multiplier=3, *, completed_only=False):
        """Return the trailing line, direction (+1/-1) and final upper and lower bands."""
        return self.calculate_indicator(data, "SUPERTREND", period=period, multiplier=multiplier,
                                        completed_only=completed_only)

    def adx(self, data, period=14, *, completed_only=False):
        """Return Wilder ADX, PLUS_DI and MINUS_DI."""
        return self.calculate_indicator(data, "ADX", period=period, completed_only=completed_only)

    def parabolic_sar(self, data, step=0.02, max_step=0.2, *, completed_only=False):
        """Return the parabolic stop-and-reverse line."""
        return self.calculate_indicator(data, "PARABOLIC_SAR", step=step, max_step=max_step,
                                        completed_only=completed_only)

    def aroon(self, data, period=14, *, completed_only=False):
        """Return Aroon up, down and oscillator using the most recent tied extreme."""
        return self.calculate_indicator(data, "AROON", period=period, completed_only=completed_only)

    def atr(self, data, period=14, *, completed_only=False):
        """Wilder average true range, seeded with a full window of true ranges."""
        return self.calculate_indicator(data, "ATR", period=period, completed_only=completed_only)

    def bollinger_bands(self, data, period=20, std_dev=2, *, source="close", completed_only=False):
        """Return BB_UPPER, BB_MIDDLE and BB_LOWER using population standard deviation."""
        return self.calculate_indicator(data, "BOLLINGER_BANDS", period=period, std_dev=std_dev,
                                        source=source, completed_only=completed_only)

    def keltner_channel(self, data, period=20, atr_period=10, multiplier=2, *,
                        source="close", completed_only=False):
        """Return KC_UPPER, KC_MIDDLE and KC_LOWER using an EMA and Wilder ATR."""
        return self.calculate_indicator(data, "KELTNER_CHANNEL", period=period, atr_period=atr_period,
                                        multiplier=multiplier, source=source, completed_only=completed_only)

    def vwap(self, data, *, reset_daily=True, completed_only=False):
        """Volume-weighted typical price, resetting by IST date when available."""
        return self.calculate_indicator(data, "VWAP", reset_daily=reset_daily, completed_only=completed_only)

    def obv(self, data, *, completed_only=False):
        """On-balance volume, seeded with the first volume of each continuous run."""
        return self.calculate_indicator(data, "OBV", completed_only=completed_only)

    def mfi(self, data, period=14, *, completed_only=False):
        """Money flow index over the given number of typical-price changes."""
        return self.calculate_indicator(data, "MFI", period=period, completed_only=completed_only)

    def volume_sma(self, data, period=20, *, completed_only=False):
        """Simple moving average of per-candle volume."""
        return self.calculate_indicator(data, "VOLUME_SMA", period=period, completed_only=completed_only)

    def ichimoku(self, data, conversion_period=9, base_period=26, span_b_period=52,
                 displacement=26, *, completed_only=False):
        """Return the projected cloud and observation-time Chikou without future data."""
        return self.calculate_indicator(data, "ICHIMOKU", conversion_period=conversion_period,
                                        base_period=base_period, span_b_period=span_b_period,
                                        displacement=displacement, completed_only=completed_only)

    def donchian_channel(self, data, period=20, *, completed_only=False):
        """Rolling high, midpoint and low including the current candle."""
        return self.calculate_indicator(data, "DONCHIAN_CHANNEL", period=period,
                                        completed_only=completed_only)

    def pivot_points(self, data, *, completed_only=False):
        """Classic levels from the prior observed IST date or prior untimed row."""
        return self.calculate_indicator(data, "PIVOT_POINTS", completed_only=completed_only)

    def crossover(self, data, left, right, *, completed_only=False):
        """True when left moves from at or below right to above it."""
        return self.calculate_indicator(data, "CROSSOVER", left=left, right=right,
                                        completed_only=completed_only)

    def crossunder(self, data, left, right, *, completed_only=False):
        """True when left moves from at or above right to below it."""
        return self.calculate_indicator(data, "CROSSUNDER", left=left, right=right,
                                        completed_only=completed_only)

    def doji(self, data, *, completed_only=False):
        return self.calculate_indicator(data, "DOJI", completed_only=completed_only)

    def hammer(self, data, *, completed_only=False):
        return self.calculate_indicator(data, "HAMMER", completed_only=completed_only)

    def inverted_hammer(self, data, *, completed_only=False):
        return self.calculate_indicator(data, "INVERTED_HAMMER", completed_only=completed_only)

    def shooting_star(self, data, *, completed_only=False):
        return self.calculate_indicator(data, "SHOOTING_STAR", completed_only=completed_only)

    def bullish_engulfing(self, data, *, completed_only=False):
        return self.calculate_indicator(data, "BULLISH_ENGULFING", completed_only=completed_only)

    def bearish_engulfing(self, data, *, completed_only=False):
        return self.calculate_indicator(data, "BEARISH_ENGULFING", completed_only=completed_only)

    def morning_star(self, data, *, completed_only=False):
        return self.calculate_indicator(data, "MORNING_STAR", completed_only=completed_only)

    def evening_star(self, data, *, completed_only=False):
        return self.calculate_indicator(data, "EVENING_STAR", completed_only=completed_only)

    def marubozu(self, data, *, completed_only=False):
        return self.calculate_indicator(data, "MARUBOZU", completed_only=completed_only)

    def inside_bar(self, data, *, completed_only=False):
        return self.calculate_indicator(data, "INSIDE_BAR", completed_only=completed_only)

    def detect_patterns(self, data, *, completed_only=False):
        return self.calculate_indicator(data, "DETECT_PATTERNS", completed_only=completed_only)

    def swing_high(self, data, left=2, right=2, *, completed_only=False):
        """Strict swing high prices on confirmation bars."""
        return self.calculate_indicator(data, "SWING_HIGH", left=left, right=right,
                                        completed_only=completed_only)

    def swing_low(self, data, left=2, right=2, *, completed_only=False):
        """Strict swing low prices on confirmation bars."""
        return self.calculate_indicator(data, "SWING_LOW", left=left, right=right,
                                        completed_only=completed_only)

    def get_support(self, data, left=2, right=2, *, completed_only=False):
        """Last confirmed swing low since the latest data gap."""
        return self.calculate_indicator(data, "GET_SUPPORT", left=left, right=right,
                                        completed_only=completed_only)

    def get_resistance(self, data, left=2, right=2, *, completed_only=False):
        """Last confirmed swing high since the latest data gap."""
        return self.calculate_indicator(data, "GET_RESISTANCE", left=left, right=right,
                                        completed_only=completed_only)

    def get_support_resistance(self, data, left=2, right=2, *, completed_only=False):
        """Aligned SUPPORT and RESISTANCE columns from confirmed swings."""
        return self.calculate_indicator(data, "GET_SUPPORT_RESISTANCE", left=left, right=right,
                                        completed_only=completed_only)

    def is_breakout(self, data, level=None, *, period=None, completed_only=False):
        """Detect a close breaking a prior range, fixed level or prior column value."""
        params = {} if period is None else {"period": period}
        return self.calculate_indicator(data, "IS_BREAKOUT", level=level,
                                        completed_only=completed_only, **params)

    def is_breakdown(self, data, level=None, *, period=None, completed_only=False):
        """Detect a close breaking a prior range, fixed level or prior column value."""
        params = {} if period is None else {"period": period}
        return self.calculate_indicator(data, "IS_BREAKDOWN", level=level,
                                        completed_only=completed_only, **params)

    def higher_high(self, data, period=1, *, completed_only=False):
        """Check whether the high is higher than period bars ago."""
        return self.calculate_indicator(data, "HIGHER_HIGH", period=period,
                                        completed_only=completed_only)

    def higher_low(self, data, period=1, *, completed_only=False):
        """Check whether the low is higher than period bars ago."""
        return self.calculate_indicator(data, "HIGHER_LOW", period=period,
                                        completed_only=completed_only)

    def lower_high(self, data, period=1, *, completed_only=False):
        """Check whether the high is lower than period bars ago."""
        return self.calculate_indicator(data, "LOWER_HIGH", period=period,
                                        completed_only=completed_only)

    def lower_low(self, data, period=1, *, completed_only=False):
        """Check whether the low is lower than period bars ago."""
        return self.calculate_indicator(data, "LOWER_LOW", period=period,
                                        completed_only=completed_only)

    def range_breakout(self, data, period=20, *, completed_only=False):
        """Prior range boundaries and close-based breakout and breakdown flags."""
        return self.calculate_indicator(data, "RANGE_BREAKOUT", period=period,
                                        completed_only=completed_only)

    def resample_candles(self, data, timeframe, **options):
        """Aggregate intraday OHLC candles using get_multi_timeframe_data options."""
        return self.get_multi_timeframe_data(data, [timeframe], **options)[timeframe]

    def get_multi_timeframe_data(self, data, timeframes, *, source_timeframe=1,
                                 completed_only=True, segment="NSE", index_expiry=None):
        """Return local IST candles keyed by the supplied timeframe labels."""
        frame = _prepare(data, False)
        for key in ("open", "high", "low", "close", "volume", "open_interest"):
            if key in frame:
                frame[key] = _numeric(frame[key])
            elif key not in ("volume", "open_interest"):
                raise ValidationError(f"Resampling requires {key}.")
        return multi_timeframe.aggregate(frame, timeframes, source_timeframe, completed_only,
                                         segment, index_expiry)

    def calculate_mtf_indicators(self, data, timeframes, indicators, **options):
        """Calculate an indicator mapping independently on each resampled frame."""
        frames = self.get_multi_timeframe_data(data, timeframes, **options)
        return {key: self.calculate_indicators(frame, indicators) for key, frame in frames.items()}

    def get_mtf_trend(self, data, timeframes, *, fast_period=9, slow_period=21, **options):
        """Summarize the latest fast and slow EMA relationship per timeframe."""
        import pandas as pd
        fast, slow = _period(fast_period), _period(slow_period)
        if fast >= slow:
            raise ValidationError("fast_period must be smaller than slow_period.")
        frames = self.calculate_mtf_indicators(data, timeframes, {"ema": [fast, slow]}, **options)
        rows = []
        for key, frame in frames.items():
            last = frame.iloc[-1] if len(frame) else {}
            a, b = last.get(f"EMA_{fast}", float("nan")), last.get(f"EMA_{slow}", float("nan"))
            trend = "INSUFFICIENT_DATA"
            if pd.notna(a) and pd.notna(b):
                trend = "BULLISH" if a > b else "BEARISH" if a < b else "NEUTRAL"
            rows.append(dict(timeframe=key, candle_end=last.get("candle_end", pd.NaT),
                             is_complete=last.get("is_complete", False), fast_ema=a, slow_ema=b,
                             trend=trend))
        return pd.DataFrame(rows).set_index("timeframe")

    def check_conditions(self, data, conditions, *, logic="AND", completed_only=False):
        """Return nullable boolean matches for comparison tuples, flags and nested groups."""
        from .strategy_signals import evaluate
        result = evaluate(_prepare(data, completed_only), conditions, logic)
        return result.rename("CONDITION").reindex(data.index)

    def get_buy_signal(self, data, conditions, *, logic="AND", completed_only=False):
        """Evaluate buy conditions independently of any sell rules."""
        return self.check_conditions(data, conditions, logic=logic,
                                     completed_only=completed_only).rename("BUY_SIGNAL")

    def get_sell_signal(self, data, conditions, *, logic="AND", completed_only=False):
        """Evaluate sell conditions independently of any buy rules."""
        return self.check_conditions(data, conditions, logic=logic,
                                     completed_only=completed_only).rename("SELL_SIGNAL")

    def generate_signal(self, data, buy_conditions=None, sell_conditions=None, *, completed_only=False):
        """Return BUY, SELL, HOLD, CONFLICT or missing for each candle without placing orders."""
        from .strategy_signals import generate
        result = generate(_prepare(data, completed_only), buy_conditions, sell_conditions)
        return result.reindex(data.index)

    def configure_indicator_cache(self, *, max_entries=32, max_bytes=32 * 1024 * 1024):
        """Reset cache limits and counters. Either limit set to zero disables reuse."""
        self._indicator_cache.configure(max_entries, max_bytes)

    def clear_indicator_cache(self):
        """Discard indicator snapshots and reset counters."""
        self._indicator_cache.clear()

    def get_indicator_cache_stats(self):
        """Report per-engine indicator reuse and estimated pandas storage."""
        return self._indicator_cache.info()

    def get_supported_indicators(self):
        """Sorted list of names registered on this instance."""
        with self._lock:
            return sorted(self._registry)

    def register_indicator(self, name, function, *, required_columns=("close",)):
        """Register a trusted callable accepting a candle frame and keyword parameters."""
        key = _name(name)
        if not callable(function) or not isinstance(required_columns, (list, tuple)):
            raise ValidationError("Supply a callable and a list or tuple of required columns.")
        columns = tuple(_name(c).lower() for c in required_columns)
        if len(set(columns)) != len(columns):
            raise ValidationError("Duplicate required columns.")
        with self._lock:
            if key in self._registry:
                raise ValidationError(f"Indicator already registered: {key}.")
            self._registry[key] = function, columns

    def _calculate(self, frame, name, params):
        import pandas as pd
        key = _name(name)
        with self._lock:
            definition = self._registry.get(key)
        if definition is None:
            raise ValidationError(f"Unsupported indicator: {key}.")
        function, columns = definition
        if "period" in params:
            params = dict(params, period=_period(params["period"]))
        try:
            bound = signature(function).bind(frame, **params)
        except (TypeError, ValueError):
            raise ValidationError(f"Invalid parameters for {key}.") from None
        def compute(data):
            return self._evaluate(data, key, function, columns, params)

        if key not in _BUILTINS:
            return compute(frame)
        bound.apply_defaults()
        options = dict(list(bound.arguments.items())[1:])

        def extend(previous, n):
            period = options.get("period", 1)
            if key == "EMA" and pd.notna(previous.iloc[-1]):
                values = _source(frame.iloc[n:], options["source"], key)
                tail = _seeded_ema(values, period, initial=float(previous.iloc[-1]))
                tail = _numeric(tail, output=True).rename(key)
            elif key in ("EMA", "WMA", "DONCHIAN_CHANNEL", "CHANGE", "HL2", "HLC3",
                          "HIGHER_HIGH", "HIGHER_LOW", "LOWER_HIGH", "LOWER_LOW"):
                # Include enough history to seed a fresh EMA following a gap.
                start = max(0, n - period)
                tail = compute(frame.iloc[start:]).iloc[n-start:]
            else:
                return None
            result = pd.concat([previous, tail])
            result.index = frame.index
            return result

        return self._indicator_cache.run(frame, key, options, compute, extend)

    @staticmethod
    def _evaluate(frame, key, function, columns, params):
        import pandas as pd
        work = frame.copy(deep=key not in _BUILTINS)
        for column in columns:
            if column not in work:
                raise ValidationError(f"{key} requires column {column}.")
            work[column] = _numeric(work[column])
        result = function(work, **params)
        if not isinstance(result, (pd.Series, pd.DataFrame)) or not result.index.equals(frame.index):
            raise ValidationError(f"{key} must return a Series or DataFrame with the original index.")
        if isinstance(result, pd.Series):
            return _numeric(result, output=True).rename(key)
        if not len(result.columns) or not result.columns.is_unique:
            raise ValidationError("Expected distinct output columns.")
        if len({_name(c) for c in result.columns}) != len(result.columns):
            raise ValidationError("Duplicate output columns after normalization.")
        return pd.DataFrame({_name(c): _numeric(result[c], output=True) for c in result.columns},
                            index=frame.index)

    def calculate_indicator(self, data, indicator, *, completed_only=False, **params):
        """Return an aligned Series or multi-column DataFrame without altering data."""
        frame = _prepare(data, completed_only)
        return self._calculate(frame, indicator, params).reindex(data.index)

    def calculate_indicators(self, data, indicators, *, completed_only=False):
        """Append indicator outputs to a new frame. Values are keyword mappings or period lists."""
        import pandas as pd
        if not isinstance(indicators, Mapping) or not indicators:
            raise ValidationError("Supply a nonempty indicator mapping.")
        frame = _prepare(data, completed_only)
        columns = set(frame.columns)
        output = data.copy()
        for name, spec in indicators.items():
            if isinstance(spec, Mapping):
                configs = [dict(spec)]
            elif isinstance(spec, (list, tuple)) and spec:
                configs = [dict(period=p) for p in spec]
            elif spec is True:
                configs = [{}]
            else:
                raise ValidationError("Use keyword mappings, nonempty period lists or True.")
            for params in configs:
                result = self._calculate(frame, name, params)
                suffix = f"_{params['period']}" if "period" in params else ""
                if isinstance(result, pd.Series):
                    result = result.to_frame()
                for label in result:
                    column = label + suffix
                    if column.lower() in columns:
                        raise ValidationError(f"Duplicate output column: {column}.")
                    columns.add(column.lower())
                    output[column] = result[label].reindex(data.index)
        return output
