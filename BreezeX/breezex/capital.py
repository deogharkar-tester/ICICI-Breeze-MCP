"""Local strategy reservations, stored as integer paise in a private or shared ledger."""
from contextlib import closing
from decimal import Decimal, InvalidOperation
from pathlib import Path
import sqlite3

from .exceptions import BreezeXError, ValidationError


def _paise(value):
    if isinstance(value, (int, float, Decimal, str)) and not isinstance(value, bool):
        try:
            amount = Decimal(str(value))
            if amount.is_finite() and 0 <= amount < 10**13:
                if not amount:
                    return 0
                if amount.adjusted() >= -2:
                    n, d = amount.as_integer_ratio()
                    result, remainder = divmod(n * 100, d)
                    if not remainder:
                        return result
        except InvalidOperation:
            pass
    raise ValidationError("Use a nonnegative INR amount below 10 trillion with at most two decimal places.")


def _name(value):
    if not isinstance(value, str) or not value.strip():
        raise ValidationError("Supply a nonempty strategy name.")
    return value.strip().casefold()


class CapitalLedger:
    def __init__(self, path):
        self.path = Path(path).expanduser().absolute() if path is not None else None
        self.memory = {}

    def apply(self, mode, change=None):
        # The client mode lock serializes memory access. BEGIN IMMEDIATE also
        # protects a shared file from concurrent writers in other processes.
        if self.path is None:
            limit, entries = self.memory.get(mode, (None, {}))
            if change:
                limit, entries = change(limit, entries.copy())
                self.memory[mode] = limit, entries
            return limit, entries.copy()
        try:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("""CREATE TABLE IF NOT EXISTS breezex_capital (
                    mode TEXT, strategy TEXT, paise INTEGER NOT NULL CHECK(paise >= 0),
                    PRIMARY KEY(mode, strategy))""")
                entries = dict(db.execute("SELECT strategy, paise FROM breezex_capital WHERE mode=?", (mode,)))
                # Empty strategy is reserved for the overall budget.
                limit = entries.pop("", None)
                if change:
                    limit, entries = change(limit, entries)
                    db.execute("DELETE FROM breezex_capital WHERE mode=?", (mode,))
                    db.executemany("INSERT INTO breezex_capital VALUES (?, ?, ?)",
                                   [(mode, "", limit)] + [(mode, k, v) for k, v in entries.items()])
                return limit, entries
        except sqlite3.Error as exc:
            raise BreezeXError("Cannot access the capital ledger. Check the file and directory.") from exc


class CapitalMixin:
    def _capital_snapshot(self, mode, change=None):
        with self._mode_lock:
            source = self._trading_mode if mode is None else mode
            if not isinstance(source, str) or source.upper() not in ("PAPER", "LIVE"):
                raise ValidationError("Use PAPER or LIVE.")
            return self._capital.apply(source.upper(), change)

    def allocate_capital(self, strategy, amount, *, total_capital=None, mode=None):
        """Set a strategy reservation in INR. Use zero to release it. Return remaining INR."""
        name, value = _name(strategy), _paise(amount)
        budget = None if total_capital is None else _paise(total_capital)

        def change(limit, entries):
            if budget is not None:
                limit = budget
            if limit is None:
                raise ValidationError("Supply total_capital for the first allocation in this mode.")
            if value:
                entries[name] = value
            else:
                entries.pop(name, None)
            if sum(entries.values()) > limit:
                raise ValidationError("Strategy reservations exceed total capital.")
            return limit, entries

        limit, entries = self._capital_snapshot(mode, change)
        return (limit - sum(entries.values())) / 100

    def get_used_capital(self, strategy=None, *, mode=None):
        """Return reserved INR for a single strategy or all strategies in the mode."""
        name = None if strategy is None else _name(strategy)
        _, entries = self._capital_snapshot(mode)
        return (sum(entries.values()) if name is None else entries.get(name, 0)) / 100

    def get_available_capital(self, *, mode=None):
        """Return unreserved local budget in INR, independent of the broker balance."""
        limit, entries = self._capital_snapshot(mode)
        if limit is None:
            raise ValidationError("Set total_capital with allocate_capital first.")
        return (limit - sum(entries.values())) / 100
