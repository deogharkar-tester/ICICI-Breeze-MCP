"""Synchronous, pull-based replay of historical candles at their close."""
from threading import TIMEOUT_MAX
from time import sleep

from ..exceptions import ValidationError
from ..trading_calendar import session_close
from .strategy import _callback_signal
from .execution import SimulatedOrders


class CandleReplay(SimulatedOrders):
    """One independent replay cursor. Use BacktestEngine.replay_candles()."""

    def __init__(self, frame, strategy, speed, *, execute_orders, quantity, limit_fill, config, sizing, rules, atr, schedules, session_rules, contract=None):
        import pandas as pd
        self._contract = contract
        self._direction = -1 if contract and contract.direction == "SHORT" else 1
        self._session_rules = session_rules
        self._rules, self._atr = rules, atr
        self._config, self._schedules = config, schedules
        self._initial_capital, self._sizing = config.initial_capital, sizing
        self._configure_execution(execute_orders, quantity, limit_fill)
        self._validity = "DAY" if config.mode == "INTRADAY" else "GTC"
        if self._auto and strategy is None:
            raise ValidationError("Automatic execution requires a strategy.")
        self._segment, self._expiry = frame.attrs.get("replay_session", ("NSE", None))
        frame.attrs.clear()
        self.strategy_name = strategy.name if strategy else None
        self._frame = frame
        self._ends = frame.candle_end.array
        self._starts = frame.timestamp.array
        self._rule_signals = frame["SIGNAL"].array if "SIGNAL" in frame else None
        self._callback = strategy if strategy and strategy.callback is not None else None
        self._signals = None
        if self._callback:
            self._signals = pd.Series(pd.NA, index=frame.index, dtype="string")
        self.set_speed(speed)
        self.reset()

    def set_speed(self, speed):
        """Set candles per second for iteration. Zero removes the delay."""
        if type(speed) not in (int, float) or not 0 <= speed < float("inf"):
            raise ValidationError("Use a finite nonnegative number of candles per second.")
        delay = 1 / speed if speed else 0
        if delay > TIMEOUT_MAX:
            raise ValidationError("Replay delay exceeds the system timer range.")
        self._delay = delay

    def reset(self):
        """Rewind this snapshot without changing the source engine."""
        self._reset_orders()
        self._position = -1
        self._clock = self._day = None
        self._paused = False
        if self._signals is not None:
            self._signals.iloc[:] = None

    def pause(self):
        """End the current iteration without advancing the cursor."""
        self._paused = True

    def resume(self):
        """Allow iteration to continue at the next candle."""
        self._paused = False
        return self

    @property
    def status(self):
        if self._position + 1 == len(self._frame):
            return "FINISHED"
        if self._paused:
            return "PAUSED"
        return "READY" if self._position < 0 else "RUNNING"

    @property
    def current_time(self):
        """Simulated IST clock, initially None."""
        return self._clock

    @property
    def session_date(self):
        return self._day

    @property
    def new_session(self):
        """True on the first observed candle of each date."""
        return self._position == 0 or (self._position > 0 and
            self._ends[self._position-1].date() != self.session_date)

    @property
    def session_closed(self):
        """True only at the scheduled exchange close, even for truncated files."""
        return self.current_time is not None and self.current_time.time() == session_close(
            self.session_date, self._segment, self._expiry)

    def _row(self, position):
        if position < 0:
            return None
        row = self._frame.iloc[position].copy()
        if self._signals is not None:
            row["SIGNAL"] = self._signals.iat[position]
        if self._auto:
            for key, value in zip(self._position_columns, self._positions[position]):
                row[key] = value
        return row

    @property
    def current_candle(self):
        return self._row(self._position)

    @property
    def previous_candle(self):
        return self._row(self._position - 1)

    def history(self):
        """Return only candles through the current close, including warm-up rows."""
        end = self._position + 1
        result = self._frame.iloc[:end].copy()
        if self._signals is not None:
            result["SIGNAL"] = self._signals.iloc[:end].copy()
        if self._auto:
            for col, key in enumerate(self._position_columns):
                result[key] = [state[col] for state in self._positions]
        if self._contract:
            from dataclasses import asdict
            result.attrs["contract"] = asdict(self._contract)
        return result

    def _advance(self):
        i = self._position + 1
        if self._callback and not self._frame.is_warmup.iat[i]:
            self._signals.iat[i] = _callback_signal(self._frame, self._callback, i)
        self._position = i
        self._clock = self._ends[i]
        self._day = self._clock.date()
        if self._pending or self._auto or self._net:
            self._process_orders(i)

    def step(self):
        """Advance one candle, even while paused. Return None at exhaustion."""
        if self.status == "FINISHED":
            return None
        self._advance()
        return self.current_candle

    def _finish(self):
        """Evaluate remaining bars without materializing a full Series at every step."""
        while self._position + 1 < len(self._frame):
            self._advance()

    def __iter__(self):
        return self

    def __next__(self):
        if self._paused or self.status == "FINISHED":
            raise StopIteration
        if self._delay and self._position >= 0:
            sleep(self._delay)
            if self._paused:
                raise StopIteration
        row = self.step()
        if row is None:
            raise StopIteration
        return row
