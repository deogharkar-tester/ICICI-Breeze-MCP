"""Compare one annual implied volatility with an earlier time series."""
from collections import deque
from collections.abc import Mapping, Set
from decimal import Decimal
from numbers import Real

from .exceptions import ValidationError


_USE_LAST = object()


def _iv(value):
    if isinstance(value, bool) or not isinstance(value, (Real, Decimal)):
        raise ValidationError("Supply numeric IV readings without missing values.")
    try:
        result = Decimal(str(value))
    except ArithmeticError:
        raise ValidationError("Supply decimal IV readings.") from None
    if not result.is_finite() or result <= 0:
        raise ValidationError("IV readings must be finite and positive.")
    return result


def _window(history, current_iv, lookback):
    if lookback is not None and (type(lookback) is not int or lookback < 2):
        raise ValidationError("Use a lookback of at least two observations or None.")
    if isinstance(history, (str, bytes, Mapping, Set)) or getattr(history, "ndim", 1) != 1:
        raise ValidationError("Supply a one-dimensional IV history, oldest first.")
    index = getattr(history, "index", None)
    if getattr(index, "inferred_type", None) in ("datetime64", "datetime", "date", "period"):
        if not index.is_unique or not index.is_monotonic_increasing:
            raise ValidationError("Use unique IV timestamps in chronological order.")
    try:
        values = iter(history)
    except TypeError:
        raise ValidationError("Supply an ordered history of annual IV readings.") from None
    limit = None if lookback is None else lookback + int(current_iv is _USE_LAST)
    window = deque(values, maxlen=limit)
    if current_iv is _USE_LAST and window:
        current_iv = window.pop()
    if len(window) < 2:
        raise ValidationError("Supply at least two earlier IV observations.")
    return _iv(current_iv), [_iv(value) for value in window]


class IVStatistics:
    """Offline historical comparisons shared by clients, engines and strategy drafts."""
    __slots__ = ()

    @staticmethod
    def get_iv_rank(iv_history, current_iv=_USE_LAST, *, lookback=252):
        """Current IV's position in the prior range, bounded to 0–100."""
        current, history = _window(iv_history, current_iv, lookback)
        low, high = min(history), max(history)
        if low == high:
            raise ValidationError("IV rank is undefined for a flat historical range.")
        if current <= low:
            return 0.0
        if current >= high:
            return 100.0
        return float(100 * (current - low) / (high - low))

    @staticmethod
    def get_iv_percentile(iv_history, current_iv=_USE_LAST, *, lookback=252):
        """Percentage of earlier observations strictly below current IV, excluding ties."""
        current, history = _window(iv_history, current_iv, lookback)
        return 100 * sum(value < current for value in history) / len(history)

    @staticmethod
    def calculate_iv_skew(chain, *, target_delta=.25, tolerance=.05):
        """Compare listed OTM call and put IVs at similar absolute Deltas."""
        from .iv_analysis import skew
        return skew(chain, target_delta, tolerance)

    @staticmethod
    def calculate_iv_term_structure(chains, *, max_snapshot_seconds=60):
        """Compare mean ATM IV across distinct expiries for one underlying."""
        from .iv_analysis import term_structure
        return term_structure(chains, max_snapshot_seconds)
