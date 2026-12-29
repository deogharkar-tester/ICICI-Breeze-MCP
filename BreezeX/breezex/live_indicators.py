"""Indicator snapshots and closed-candle notifications on the market feed."""
from dataclasses import dataclass
from datetime import timedelta
from threading import Thread
from uuid import uuid4

from . import live_candles
from .exceptions import ValidationError
from .symbol_mapper import normalize


@dataclass
class _Watch:
    symbol: str
    indicator: str
    timeframe: object
    step: timedelta
    params: dict
    callback: object
    last_end: object


def _event(frame, position=-1):
    row = frame.iloc[position]
    return dict(trading_symbol=frame.attrs["trading_symbol"],
                indicator=frame.attrs["indicator"], timeframe_minutes=frame.attrs["timeframe_minutes"],
                timestamp=row.timestamp, candle_end=row.candle_end, is_closed=bool(row.is_closed),
                is_partial=bool(row.is_partial),
                values=row[list(frame.attrs["outputs"])].to_dict())


class LiveIndicatorMixin:
    def get_live_indicator(self, tradingsymbol, indicator, timeframe=1, *, completed_only=True, **params):
        """Return session candles with one registered indicator's output columns."""
        bars = self.get_live_candles(tradingsymbol, timeframe, completed_only=completed_only)
        if completed_only and len(bars):
            bars = bars.loc[~bars.is_partial].reset_index(drop=True)
        values = self.calculate_indicator(bars, indicator, **params)
        if values.ndim == 1:
            values = values.to_frame()
        if set(values.columns.str.lower()).intersection(bars.columns):
            raise ValidationError("Indicator output conflicts with a live candle column.")
        result = bars.join(values)
        result.attrs.update(bars.attrs, indicator=indicator.strip().upper(), outputs=tuple(values.columns))
        return result

    def get_latest_indicator(self, tradingsymbol, indicator, timeframe=1, *, completed_only=True, **params):
        """Return the last event including warm-up values, or None without eligible bars."""
        frame = self.get_live_indicator(tradingsymbol, indicator, timeframe,
                                        completed_only=completed_only, **params)
        return None if frame.empty else _event(frame)

    def subscribe_indicator(self, tradingsymbol, indicator, callback, timeframe=1, **params):
        """Notify callback(event) on future complete candles. Return an unsubscribe handle."""
        if not callable(callback) or "completed_only" in params:
            raise ValidationError("Supply a callable. Notifications use completed candles only.")
        name = normalize(tradingsymbol)
        router = self._stream.ticks
        with router.condition:
            book = router.candles.get(router.tokens.get(name))
        frame = self.get_live_indicator(name, indicator, timeframe, **params)
        last = None if frame.empty else frame.candle_end.iloc[-1]
        handle = uuid4().hex
        with router.condition:
            if book is None or router.candles.get(router.tokens.get(name)) is not book:
                raise ValidationError("Quote subscription changed during registration.")
            step = timedelta(minutes=live_candles.timeframe(timeframe))
            router.watches[handle] = _Watch(name, indicator, timeframe, step, params, callback, last)
            if router.indicator_worker is None:
                router.indicator_worker = Thread(target=self._indicator_loop, daemon=True,
                                                 name="BreezeX-indicators")
                router.indicator_worker.start()
            router.condition.notify_all()
        return handle

    def unsubscribe_indicator(self, handle):
        """Stop future notifications without leaving the quote room."""
        if not isinstance(handle, str):
            raise ValidationError("Supply an indicator subscription handle.")
        router = self._stream.ticks
        with router.condition:
            removed = router.watches.pop(handle, None)
            router.condition.notify_all()
            return removed is not None

    def _indicator_loop(self):
        from .stream import _now
        router = self._stream.ticks
        checked = {}
        while True:
            with router.condition:
                if not router.watches:
                    router.indicator_worker = None
                    return
                minute = _now().replace(second=0, microsecond=0)
                pending = []
                for handle, watch in router.watches.items():
                    book = router.candles.get(router.tokens.get(watch.symbol))
                    if book is None or not book.bars or book.day != minute.date():
                        continue
                    # A shortened final bar closes at the session boundary.
                    boundary = (book.closing if minute >= book.closing else
                                book.opening + ((minute - book.opening) // watch.step) * watch.step)
                    if boundary <= book.opening or checked.get(handle) == (book, boundary):
                        continue
                    checked[handle] = (book, boundary)
                    pending.append((handle, watch, book))
                checked = {k: v for k, v in checked.items() if k in router.watches}
                if not pending:
                    router.condition.wait(timeout=1)
                    continue
            for handle, watch, book in pending:
                try:
                    frame = self.get_live_indicator(watch.symbol, watch.indicator,
                                                    watch.timeframe, **watch.params)
                    for i, end in enumerate(frame.candle_end):
                        if watch.last_end is not None and end <= watch.last_end:
                            continue
                        with router.condition:
                            if (router.watches.get(handle) is not watch or
                                    router.candles.get(router.tokens.get(watch.symbol)) is not book):
                                break
                            watch.last_end = end
                        try:
                            watch.callback(_event(frame, i))
                        except Exception:
                            with router.condition:
                                router.stats["callback_errors"] += 1
                except Exception:
                    with router.condition:
                        router.stats["indicator_errors"] = router.stats.get("indicator_errors", 0) + 1
