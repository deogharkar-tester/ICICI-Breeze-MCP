"""Opt-in caps on daily orders and concurrent instrument exposure."""
from contextlib import closing
from numbers import Integral
import sqlite3
from time import monotonic

from . import api, trading_calendar as calendar
from .exceptions import BreezeXError, InvalidResponseError, ValidationError
from .instrument_frame import _frame
from .order_tracking import _broker_snapshot
from .portfolio import _contract, _live_positions


def _count(value):
    if isinstance(value, bool) or not isinstance(value, Integral) or not 0 < value < 2**63:
        raise ValidationError("Limits must be positive integers.")
    return int(value)


class TradeLimits:
    def __init__(self, path):
        self.path = path
        self.memory = {}

    def settings(self, mode, trades=None, positions=None):
        def merge(old):
            return (old[0] if trades is None else trades,
                    old[1] if positions is None else positions)

        if self.path is None:
            if trades is not None or positions is not None:
                self.memory[mode] = merge(self.memory.get(mode, (None, None)))
            return self.memory.get(mode, (None, None))
        try:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("""CREATE TABLE IF NOT EXISTS breezex_trade_limits
                            (mode TEXT PRIMARY KEY, trades INTEGER, positions INTEGER)""")
                old = db.execute("SELECT trades, positions FROM breezex_trade_limits WHERE mode=?",
                                 (mode,)).fetchone()
                result = merge(old or (None, None))
                if trades is not None or positions is not None:
                    db.execute("INSERT OR REPLACE INTO breezex_trade_limits VALUES (?, ?, ?)",
                               (mode, *result))
                return result
        except sqlite3.Error as exc:
            raise BreezeXError("Cannot access trade limit settings.") from exc


def _paper_usage(book, day):
    symbols = set(book.open_costs)
    trades = 0
    for record in book.orders.values():
        order = record["order"]
        if order.checked_at.date() != day:
            continue
        if record["status"] == "OPEN":
            symbols.add((order.tradingsymbol, order.exchange))
        if record["status"] in ("OPEN", "FILLED"):
            trades += 1
    return trades, symbols


def _live_usage(client, state, now, need_symbols):
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    trades, seen, symbols = 0, set(), set()
    frame = None
    for exchange in ("NSE", "NFO"):
        rows = api.call(state, api.orders, exchange, start, now)["data"]
        if not isinstance(rows, list):
            raise InvalidResponseError("Expected the daily order book.")
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("order_id"), str):
                raise InvalidResponseError("Invalid daily order record.")
            key = row["order_id"].replace(" ", "")
            if not key or (exchange, key) in seen:
                raise InvalidResponseError("Missing or duplicate daily order ID.")
            seen.add((exchange, key))
            item = _broker_snapshot([row], key, exchange)
            if item["status"] == "UNKNOWN":
                raise InvalidResponseError("Unknown order status in trade limit check.")
            if item["status"] == "REJECTED" and not item["filled_quantity"]:
                continue
            if item["status"] in ("CANCELLED", "EXPIRED"):
                unfilled = item["filled_quantity"] == 0 or (
                    item["quantity"] and item["cancelled_quantity"] == item["quantity"])
                if unfilled:
                    continue
            trades += 1
            if need_symbols and not item["is_terminal"]:
                if frame is None:
                    frame = _frame(client._instrument_dir)
                symbols.add((_contract(frame, row, exchange), exchange))
    for key, order in state.live_orders.items():
        if order.checked_at.date() == now.date() and (order.exchange, key) not in seen:
            raise ValidationError("A submitted order is missing from the daily order book. Retry after reconciliation.")
    if need_symbols:
        symbols.update(_live_positions(client, state, None))
    return trades, symbols


class TradeLimitMixin:
    def set_trade_limits(self, max_trades, *, max_open_positions=None, mode=None):
        """Set a daily order cap and optionally update the concurrent position cap."""
        trades = _count(max_trades)
        positions = None if max_open_positions is None else _count(max_open_positions)
        with self._mode_lock:
            self._trade_limits.settings(self._daily_mode(mode), trades, positions)
        return trades

    def set_position_limits(self, max_open_positions, *, mode=None):
        """Set the cap on distinct open and pending instruments."""
        positions = _count(max_open_positions)
        with self._mode_lock:
            self._trade_limits.settings(self._daily_mode(mode), positions=positions)
        return positions

    def check_trade_limits(self, *, mode=None):
        """Return current counts including reserved slots. LIVE reads orders and positions."""
        source = self._daily_mode(mode)
        if source == "PAPER":
            with self._mode_lock, self._stream.ticks.condition:
                now = calendar._now()
                trades, symbols = _paper_usage(self._stream.ticks.paper, now.date())
        else:
            state = self._session
            with state.lock:
                now = calendar._now()
                trades, symbols = _live_usage(self, state, now, True)
                if state is not self._session or now.date() != calendar._now().date():
                    raise ValidationError("Session or trading date changed during limit check.")
        maximum, positions = self._trade_limits.settings(source)
        return dict(mode=source, date=now.date().isoformat(), trades=trades,
                    max_trades=maximum, open_positions=len(symbols), max_open_positions=positions)

    def _trade_preflight(self, state):
        limits = self._trade_limits.settings("LIVE")
        if limits == (None, None):
            return None
        now = calendar._now()
        started = monotonic()
        usage = _live_usage(self, state, now, limits[1] is not None)
        return limits, now.date(), started, usage

    def _guard_trades(self, order, snapshot=None, *, paper_book=None):
        mode = order.trading_mode
        limits = self._trade_limits.settings(mode)
        if limits == (None, None):
            return
        day = calendar._now().date()
        if day != order.checked_at.date():
            raise ValidationError("Trading date changed during trade limit check.")
        if mode == "PAPER":
            book = self._stream.ticks.paper if paper_book is None else paper_book
            trades, symbols = _paper_usage(book, day)
        else:
            if (snapshot is None or snapshot[:2] != (limits, day) or monotonic() - snapshot[2] > 5):
                raise ValidationError("Trade limit snapshot unavailable or expired. Retry the check.")
            if any(identity[0] == "LIVE" for identity in self._order_safety.uncertain):
                raise ValidationError("Reconcile uncertain submissions before placing more orders.")
            trades, symbols = snapshot[3]
        maximum, positions = limits
        if maximum is not None and trades >= maximum:
            raise ValidationError("Maximum daily trades reached. Use dedicated exits or cancellation.")
        if positions is not None and len(symbols | {(order.tradingsymbol, order.exchange)}) > positions:
            raise ValidationError("Maximum open positions reached. Use dedicated exits or cancellation.")
