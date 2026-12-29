"""One-shot IST square-off and latched entry protection."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime
import re
import sqlite3
from threading import Timer

from . import api, trading_calendar as calendar
from .exceptions import BatchCancellationError, BreezeXError, InvalidResponseError, ValidationError
from .holdings import _prices
from .order_tracking import _broker_snapshot


class KillState:
    def __init__(self, path):
        self.path = path
        self.stopped = set()
        self.running = False
        self.timer = None
        self.status = {"status": "idle"}

    def access(self, mode, stop=None):
        if stop:
            self.stopped.add(mode)
        if self.path is not None:
            try:
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute("CREATE TABLE IF NOT EXISTS breezex_kill (mode TEXT PRIMARY KEY)")
                    if stop:
                        db.execute("INSERT OR IGNORE INTO breezex_kill VALUES (?)", (mode,))
                    elif stop is False:
                        db.execute("DELETE FROM breezex_kill WHERE mode=?", (mode,))
                    elif db.execute("SELECT 1 FROM breezex_kill WHERE mode=?", (mode,)).fetchone():
                        return True
            except sqlite3.Error as exc:
                raise BreezeXError("Cannot access kill switch storage.") from exc
        if stop is False:
            self.stopped.discard(mode)
        return mode in self.stopped


class SquareoffMixin:
    def _entry_guard(self, mode):
        if self._kill.running or self._kill.access(mode):
            raise ValidationError("Kill switch active. New orders and ordinary amendments are disabled.")

    def _cancel_timer(self):
        if self._kill.running:
            raise ValidationError("Square-off in progress. Wait for its result.")
        if self._kill.timer is not None:
            self._kill.timer.cancel()
            self._kill.timer = None
            self._kill.status["status"] = "cancelled"

    def cancel_auto_squareoff(self):
        """Disarm the pending timer without unlocking the account."""
        with self._mode_lock:
            armed = self._kill.timer is not None
            self._cancel_timer()
            return armed

    def get_squareoff_status(self):
        """Copy the latest schedule or execution report and current mode lock."""
        with self._mode_lock:
            return dict(deepcopy(self._kill.status), current_mode=self._trading_mode,
                        locked=self._kill.access(self._trading_mode))

    def reset_kill_switch(self, *, confirm=False, confirm_live=False):
        """Explicitly release the current mode's lock after independent reconciliation."""
        with self._mode_lock:
            self._confirm_squareoff(confirm_live)
            if confirm is not True or self._kill.running:
                raise ValidationError("After checking positions and orders, pass confirm=True while idle.")
            self._kill.access(self._trading_mode, False)
            self._mode_generation += 1

    def _confirm_squareoff(self, confirm_live):
        if type(confirm_live) is not bool or confirm_live != (self._trading_mode == "LIVE"):
            raise ValidationError("Use confirm_live=True only for the active LIVE mode.")

    def _squareoff_plan(self, prices, paper_prices, confirm_live):
        self._confirm_squareoff(confirm_live)
        if confirm_live and (prices is None or paper_prices is not None):
            raise ValidationError("LIVE requires explicit limit prices and no simulated prices.")
        return (None if prices is None else _prices(prices),
                {} if paper_prices is None else _prices(paper_prices), confirm_live)

    def set_auto_squareoff(self, time="15:15", *, prices=None, paper_prices=None, confirm_live=False):
        """Arm a one-shot timer for a future HH:MM today in IST. The process must stay alive."""
        if not isinstance(time, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", time):
            raise ValidationError("Use a 24-hour HH:MM time in IST.")
        with self._mode_lock:
            plan = self._squareoff_plan(prices, paper_prices, confirm_live)
            now = calendar._now()
            due = datetime.combine(now.date(), datetime.strptime(time, "%H:%M").time(), tzinfo=calendar.IST)
            if due <= now or not calendar.is_market_open(due):
                raise ValidationError("Choose a future time in today's continuous IST session.")
            self._cancel_timer()
            timer = Timer((due - now).total_seconds(), lambda: self._scheduled(timer, due, plan))
            timer.daemon = True
            self._kill.status = dict(status="armed", mode=self._trading_mode, due=due.isoformat())
            self._kill.timer = timer
            try:
                timer.start()
            except RuntimeError:
                self._cancel_timer()
                raise
            return due

    def _scheduled(self, timer, due, plan):
        with self._mode_lock:
            if timer is not self._kill.timer:
                return
            self._kill.timer = None
            now = calendar._now()
            if not 0 <= (now - due).total_seconds() < 60:
                self._kill.status["status"] = "missed"
                self._mode_generation += 1
                try:
                    self._kill.access(self._trading_mode, True)
                except BreezeXError:
                    self._kill.status["storage_error"] = True
                return
            self._begin_squareoff()
        self._run_squareoff(*plan)

    def kill_switch(self, *, prices=None, paper_prices=None, confirm_live=False):
        """Latch entries, cancel this client's orders and attempt limit exits. Inspect the report."""
        with self._mode_lock:
            plan = self._squareoff_plan(prices, paper_prices, confirm_live)
            self._cancel_timer()
            self._begin_squareoff()
        return self._run_squareoff(*plan)

    def _begin_squareoff(self):
        self._mode_generation += 1
        self._kill.running = True
        self._kill.status = dict(status="running", mode=self._trading_mode)
        try:
            self._kill.access(self._trading_mode, True)
        except BreezeXError:
            self._kill.status["storage_error"] = True  # In-memory lock still applies.

    def _pending_ids(self, live, report):
        if not live:
            router = self._stream.ticks
            with router.condition:
                return [key for key, row in router.paper.orders.items() if row["status"] == "OPEN"]
        now = calendar._now()
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        pending, seen = [], set()
        for ex in ("NSE", "NFO"):
            rows = self._call(api.orders, ex, start, now)["data"]
            if not isinstance(rows, list):
                raise InvalidResponseError("Cannot verify pending orders.")
            for row in rows:
                if not isinstance(row, dict) or not isinstance(row.get("order_id"), str):
                    raise InvalidResponseError("Incomplete order details.")
                key = row["order_id"].replace(" ", "")
                if not key:
                    raise InvalidResponseError("Missing order identity.")
                item = _broker_snapshot([row], key, ex)
                seen.add(key)
                if not item["is_terminal"]:
                    pending.append(key)
                elif key in report["submitted"].values() and item["status"] != "FILLED":
                    report["errors"][key] = "exit_not_filled"
        for key in set(report["cancelled"]).union(report["submitted"].values()) - seen:
            report["errors"][key] = "missing_order_record"
        if any(identity[0] == "LIVE" for identity in self._order_safety.uncertain):
            report["errors"]["uncertain"] = "unresolved_submission"
        return pending

    def _run_squareoff(self, prices, references, live):
        report = dict(self._kill.status, cancelled=[], submitted={}, errors={},
                      remaining=None, pending=None, verified_flat=False)
        mode = report["mode"]
        errors = report["errors"]
        try:
            try:
                report["cancelled"] = self.cancel_all_orders(confirm_live=live)
            except BatchCancellationError as exc:
                report["cancelled"] = exc.acknowledged
                errors["cancel"] = exc.status
                report["failed_order_id"] = exc.failed_order_id
                report["unattempted"] = exc.unattempted
            except BreezeXError as exc:
                errors["cancel"] = exc.status
            positions = self.get_open_positions(mode=mode)
            for row in positions.itertuples():
                name = row.tradingsymbol
                try:
                    reference = references.get(name)
                    limit = prices.get(name) if prices is not None else reference
                    if limit is None and prices is None:
                        limit = self.get_cached_ltp(name, max_age_seconds=5)
                    if limit is None:
                        errors[name] = "missing_limit_price"
                        continue
                    report["submitted"][name] = self.exit_position(
                        name, exchange=row.exchange, price=limit,
                        paper_price=reference, confirm_live=live)
                except BreezeXError as exc:
                    errors[name] = exc.status
            try:
                report["pending"] = self._pending_ids(live, report)
            except BreezeXError as exc:
                errors["order_verification"] = exc.status
            report["remaining"] = self.get_open_positions(mode=mode).to_dict("records")
            report["verified_flat"] = not (errors or report["pending"] or report["remaining"])
        except BreezeXError as exc:
            errors["reconciliation"] = exc.status
        except Exception:
            errors["execution"] = "unexpected_error"
        finally:
            with self._mode_lock:
                report["status"] = "flat" if report["verified_flat"] else "review_required"
                self._kill.status = deepcopy(report)
                self._kill.running = False
        return report
