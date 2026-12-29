"""IST order windows and time-based exits for historical replay."""
from dataclasses import asdict, dataclass
from datetime import time, timedelta
from decimal import Decimal

from .. import trading_calendar as cal
from ..exceptions import ValidationError


def _clock(value):
    if value is None:
        return None
    if (isinstance(value, str) and len(value) == 5 and value[2] == ":"
            and value[:2].isdigit() and value[3:].isdigit()):
        try:
            value = time(int(value[:2]), int(value[3:]))
        except ValueError:
            pass
    if not isinstance(value, time) or value.tzinfo is not None or value.second or value.microsecond:
        raise ValidationError("Supply an IST time in HH:MM format.")
    return value


@dataclass(frozen=True)
class TradingSession:
    entry_start: time | None = None
    entry_end: time | None = None
    exit_start: time | None = None
    exit_end: time | None = None
    squareoff_time: time | None = None
    max_holding_bars: int | None = None
    max_holding_days: int | None = None
    settle_at_end: bool = False


class SessionSettings:
    def set_trading_session(self, *, entry_start=None, entry_end=None, exit_start=None, exit_end=None,
                            squareoff_time=None,
                            max_holding_bars=None, max_holding_days=None, settle_at_end=False):
        """Replace session rules for subsequent replays. Times use IST."""
        start, end, cutoff = map(_clock, (entry_start, entry_end, squareoff_time))
        exit_start, exit_end = _clock(exit_start), _clock(exit_end)
        if exit_start and exit_end and exit_start >= exit_end:
            raise ValidationError("exit_start must precede exit_end.")
        if start and end and start >= end:
            raise ValidationError("entry_start must precede entry_end.")
        if cutoff and ((start and start >= cutoff) or (end and end > cutoff)):
            raise ValidationError("The entry window must end by squareoff_time.")
        for limit in (max_holding_bars, max_holding_days):
            if limit is not None and (type(limit) is not int or limit < 1):
                raise ValidationError("Use positive integer holding limits.")
        if type(settle_at_end) is not bool:
            raise ValidationError("settle_at_end must be boolean.")
        with self._lock:
            self._session_rules = TradingSession(start, end, exit_start, exit_end, cutoff,
                                                  max_holding_bars, max_holding_days, settle_at_end)

    def get_trading_session(self):
        with self._lock:
            return asdict(self._session_rules)


class SessionExecution:
    def _reset_holding(self):
        self._entry_bar = None
        self._holding_days = 0
        self._last_held_date = None

    def _track_holding(self, old):
        if not self._net:
            self._reset_holding()
        elif self._net * old <= 0:
            self._entry_bar = self._position
            self._holding_days = 1
            self._last_held_date = self.session_date

    def _cutoff(self):
        closing = cal.session_close(self.session_date, self._segment, self._expiry)
        return min(closing, self._session_rules.squareoff_time or closing)

    def _entry_allowed(self, when, at_open):
        rules = self._session_rules
        # Intrabar time is unknown. Require the whole interval inside the window.
        start = when.time() if at_open else self._bar_open().time()
        end = rules.entry_end
        if self._validity == "DAY":
            end = min(end or time.max, self._cutoff())
        if rules.entry_start and start < rules.entry_start:
            return False
        return end is None or (start < end and (at_open or when.time() <= end))

    def _signal_exit_allowed(self, when):
        start, end = self._session_rules.exit_start, self._session_rules.exit_end
        return (start is None or start <= when.time()) and (end is None or when.time() < end)

    def _bar_open(self):
        start = self._starts[self._position]
        if start == start.normalize():
            return start.combine(self.session_date, cal.session_open(self.session_date))
        return start

    def _cancel_pending(self):
        for order in self._pending.values():
            order["status"] = "CANCELLED"
        self._pending.clear()

    def _close_position(self, reason, *, at_open=False):
        self._cancel_pending()
        if not self._net:
            return
        when = self._bar_open() if at_open else self.current_time
        prices = self._frame.open if at_open else self._frame.close
        price = Decimal(str(prices.iat[self._position]))
        side = "SELL" if self._net > 0 else "BUY"
        key = self._submit(side, abs(self._net), "MARKET", None, None, "DAY")
        order = self._pending[key]
        order.update(exit_reason=reason, submitted_at=when, delayed_exit=at_open)
        self._fill(order, price, when, at_open, at_close=not at_open)

    def _overdue_exit(self):
        """Detect missed cutoffs only when the next observed candle arrives."""
        if not self._net:
            return False
        today = self.session_date
        crossed_date = self._last_held_date != today
        if crossed_date:
            day = self._last_held_date
            while day < today:
                day += timedelta(days=1)
                self._holding_days += int(cal.cache_day(day))
            self._last_held_date = today
        past_cutoff = self._bar_open().time() >= self._cutoff()
        if self._validity == "DAY" and (crossed_date or past_cutoff):
            self._close_position("SQUARE_OFF", at_open=True)
            return True
        limit = self._session_rules.max_holding_days
        if limit and (self._holding_days > limit or (self._holding_days == limit and past_cutoff)):
            self._close_position("MAX_HOLDING_DAYS", at_open=True)
            return True
        return False

    def _at_expiry(self):
        return self._contract and self.session_date == self._contract.expiry and self.session_closed

    def _settle_bar(self):
        if self._at_expiry():
            self._close_position("EXPIRY")
            return True
        rules = self._session_rules
        cutoff = self.current_time.time() >= self._cutoff()
        if self._validity == "DAY" and cutoff:
            if self._net or (rules.settle_at_end and self.status == "FINISHED"):
                self._close_position("SQUARE_OFF")
            else:
                for key, order in list(self._pending.items()):
                    if order["validity"] == "DAY":
                        order["status"] = "EXPIRED"
                        del self._pending[key]
            return True
        if self._net and rules.max_holding_days and self._holding_days >= rules.max_holding_days and cutoff:
            self._close_position("MAX_HOLDING_DAYS")
            return True
        if self._net and rules.max_holding_bars and self._position - self._entry_bar + 1 >= rules.max_holding_bars:
            self._close_position("MAX_HOLDING_BARS")
            return True
        if rules.settle_at_end and self.status == "FINISHED":
            self._close_position("END_OF_BACKTEST")
            return True
        return False
