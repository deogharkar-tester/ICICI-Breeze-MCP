"""Opt-in intraday gross P&L gate for new orders and ordinary amendments."""
from contextlib import closing
from dataclasses import dataclass, replace
from decimal import Decimal, localcontext, ROUND_HALF_UP
import sqlite3
from threading import Lock
from time import monotonic

from . import trading_calendar as calendar
from .capital import _paise
from .exceptions import BreezeXError, MarketDataUnavailableError, ValidationError
from .realized import live_realized


@dataclass(frozen=True)
class Trail:
    activation: int
    lock: int
    step: int
    day: str
    peak: int | None = None

    @property
    def floor(self):
        if self.peak is None:
            return None
        return self.lock + ((self.peak - self.activation) // self.step) * self.step

    def observe(self, pnl):
        if pnl >= self.activation and (self.peak is None or pnl > self.peak):
            return replace(self, peak=pnl)
        return self

    def status(self):
        return dict(activate_at=self.activation / 100, lock_profit=self.lock / 100,
                    trail_by=self.step / 100, active=self.peak is not None,
                    peak_pnl=None if self.peak is None else self.peak / 100,
                    floor=None if self.floor is None else self.floor / 100)


def _breach(rows, day):
    return next((key for key, (_, date) in rows.items() if date == day), None)


class DailyLimits:
    """Update limits, high-water mark and daily lock together per mode."""
    def __init__(self, path):
        self.path = path
        self.memory = {}
        self.lock = Lock()

    def access(self, mode, *, kind=None, limit=None, observation=None):
        day = _day()

        def update(rows):
            trail, breached = rows["trailing"]
            if trail and trail.day != day:
                trail = replace(trail, day=day, peak=None)
                rows["trailing"] = trail, breached
            if kind == "trailing":
                if trail and trail.peak is not None:
                    if (trail.activation, trail.lock, trail.step) != limit:
                        raise ValidationError("Cannot replace an active trailing rule until the next IST day.")
                else:
                    rows[kind] = Trail(*limit, day), breached
            elif kind:
                rows[kind] = limit, rows[kind][1]
            if observation is not None and not _breach(rows, day):
                observed_day, pnl = observation
                if observed_day != day:
                    raise ValidationError("Day changed during daily P&L check.")
                loss, profit = rows["loss"][0], rows["profit"][0]
                if trail:
                    trail = trail.observe(pnl)
                    rows["trailing"] = trail, breached
                if loss is not None and pnl <= -loss:
                    rows["loss"] = loss, day
                elif profit is not None and pnl >= profit:
                    rows["profit"] = profit, day
                elif trail and trail.floor is not None and pnl <= trail.floor:
                    rows["trailing"] = trail, day
            return rows

        if self.path is None:
            with self.lock:
                rows = self.memory.get(mode, dict.fromkeys(("loss", "profit", "trailing"), (None, None)))
                self.memory[mode] = update(rows.copy())
                return self.memory[mode].copy()
        tables = {"loss": "breezex_daily_loss", "profit": "breezex_daily_profit"}
        try:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                rows = {}
                for key, table in tables.items():
                    db.execute(f"""CREATE TABLE IF NOT EXISTS {table}
                               (mode TEXT PRIMARY KEY, paise INTEGER NOT NULL, breached TEXT)""")
                    row = db.execute(f"SELECT paise, breached FROM {table} WHERE mode=?",
                                     (mode,)).fetchone()
                    rows[key] = row or (None, None)
                db.execute("""CREATE TABLE IF NOT EXISTS breezex_trailing_pnl
                           (mode TEXT PRIMARY KEY, activation INTEGER, initial_floor INTEGER,
                            step INTEGER, day TEXT, peak INTEGER, breached TEXT)""")
                row = db.execute("""SELECT activation, initial_floor, step, day, peak, breached
                                    FROM breezex_trailing_pnl WHERE mode=?""", (mode,)).fetchone()
                rows["trailing"] = (Trail(*row[:5]), row[5]) if row else (None, None)
                before = rows.copy()
                update(rows)
                for key, table in tables.items():
                    if rows[key] != before[key]:
                        db.execute(f"INSERT OR REPLACE INTO {table} VALUES (?, ?, ?)", (mode, *rows[key]))
                if rows["trailing"] != before["trailing"]:
                    trail, breached = rows["trailing"]
                    db.execute("INSERT OR REPLACE INTO breezex_trailing_pnl VALUES (?, ?, ?, ?, ?, ?, ?)",
                               (mode, trail.activation, trail.lock, trail.step, trail.day, trail.peak, breached))
                return rows
        except sqlite3.Error as exc:
            raise BreezeXError("Cannot access the daily P&L ledger.") from exc


def _day():
    return calendar._now().date().isoformat()


class DailyGuardMixin:
    def _daily_mode(self, mode):
        source = self.get_trading_mode() if mode is None else mode
        if not isinstance(source, str) or source.upper() not in ("LIVE", "PAPER"):
            raise ValidationError("Use PAPER or LIVE.")
        return source.upper()

    def set_trailing_pnl(self, activate_at, lock_profit, trail_by, *, mode=None):
        """Set a stepped INR floor. Each full step above activation raises the floor one step."""
        activation, lock, step = map(_paise, (activate_at, lock_profit, trail_by))
        if not step or lock >= activation:
            raise ValidationError("Require 0 <= lock_profit < activate_at and positive trail_by.")
        with self._mode_lock:
            rows = self._daily_limits.access(self._daily_mode(mode), kind="trailing",
                                             limit=(activation, lock, step))
            return rows["trailing"][0].status()

    def check_trailing_pnl(self, *, mode=None):
        """Observe portfolio P&L and return the current floor, peak and daily lock state."""
        status = self._check_daily(mode)
        status.setdefault("trailing", None)
        status.setdefault("reason", "loss" if status["blocked"] else None)
        return status

    def set_max_loss(self, amount, *, mode=None):
        """Enable a positive daily gross loss threshold in INR. An existing breach remains locked."""
        return self._set_daily_limit("loss", amount, mode)

    def set_max_profit(self, amount, *, mode=None):
        """Lock new orders once observed intraday gross P&L reaches this positive INR target."""
        return self._set_daily_limit("profit", amount, mode)

    def _set_daily_limit(self, kind, amount, mode):
        limit = _paise(amount)
        if not limit:
            raise ValidationError(f"Daily maximum {kind} must be positive.")
        with self._mode_lock:
            source = self._daily_mode(mode)
            self._daily_limits.access(source, kind=kind, limit=limit)
        return limit / 100

    def _daily_preflight(self, state):
        # Broker reads precede the final write lock and use the existing session lock.
        limits = self._daily_limits.access("LIVE")
        day = _day()
        if not any(limit for limit, _ in limits.values()) or any(d == day for _, d in limits.values()):
            return None
        realized, costs = live_realized(self, state, None, None, None, intraday=True)
        return day, monotonic(), realized, costs

    def check_max_loss(self, *, mode=None):
        """Evaluate configured daily guards together and return the order lock status."""
        return self._check_daily(mode)

    def check_max_profit(self, *, mode=None):
        """Evaluate configured daily guards and report the profit target and lock reason."""
        status = self._check_daily(mode)
        status.setdefault("max_profit", None)
        status.setdefault("reason", "loss" if status["blocked"] else None)
        return status

    def _check_daily(self, mode):
        source = self._daily_mode(mode)
        if source == "PAPER":
            with self._mode_lock, self._stream.ticks.condition:
                return self._daily_status(source)
        state = self._session
        with state.lock:
            snapshot = self._daily_preflight(state)
            with self._mode_lock:
                if self._session is not state:
                    raise ValidationError("Session changed during daily P&L check.")
                return self._daily_status(source, snapshot)

    @staticmethod
    def _status(mode, day, limits, pnl=None):
        loss, profit, trail = (limits[key][0] for key in ("loss", "profit", "trailing"))
        reason = _breach(limits, day)
        status = dict(mode=mode, date=day, max_loss=None if loss is None else loss / 100,
                      blocked=reason is not None, pnl=pnl)
        if profit is not None:
            status.update(max_profit=profit / 100, reason=reason)
        if trail:
            status.update(trailing=trail.status(), reason=reason)
        return status

    def _daily_status(self, mode, snapshot=None):
        day = _day()
        limits = self._daily_limits.access(mode)
        if not any(value for value, _ in limits.values()) or _breach(limits, day):
            return self._status(mode, day, limits)
        with localcontext() as ctx:
            ctx.prec = 48
            if mode == "PAPER":
                book = self._stream.ticks.paper
                today = book.fill_day == calendar._now().date()
                if (today and book.carried) or (not today and book.open_costs):
                    raise ValidationError("Daily P&L protection requires a flat start to the IST day.")
                costs = book.open_costs
                pnl = Decimal(0)
                if today:
                    pnl = sum(book.realized.values(), pnl) - sum(book.day_start.values())
            else:
                if snapshot is None or snapshot[0] != day or monotonic() - snapshot[1] > 5:
                    raise ValidationError("Daily P&L snapshot unavailable or expired. Retry the check.")
                _, _, realized, costs = snapshot
                pnl = sum(realized.values(), Decimal(0))
            if costs:
                marks = self.get_cached_ltp_data([symbol for symbol, _ in costs], max_age_seconds=5)
                for (symbol, _), (units, average) in costs.items():
                    mark = marks.get(symbol)
                    if mark is None or not 0 < mark < float("inf"):
                        raise MarketDataUnavailableError(f"Fresh cached LTP required for {symbol}.")
                    pnl += (Decimal(str(mark)) - average) * units
            if day != _day():
                raise ValidationError("Day changed during daily P&L check.")
            paise = int((pnl * 100).to_integral_value(rounding=ROUND_HALF_UP))
            limits = self._daily_limits.access(mode, observation=(day, paise))
            return self._status(mode, day, limits, paise / 100)

    def _guard_daily(self, mode, snapshot=None):
        status = self._daily_status(mode, snapshot)
        if status["blocked"]:
            reason = status.get("reason", "loss")
            label = "Trailing P&L floor" if reason == "trailing" else f"Daily maximum {reason}"
            raise ValidationError(f"{label} reached. Use cancellation or dedicated exits.")
