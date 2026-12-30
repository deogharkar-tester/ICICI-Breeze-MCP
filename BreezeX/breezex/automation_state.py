"""Transactional strategy checkpoints with an explicit, data-only JSON format."""
from contextlib import closing
from copy import deepcopy
from dataclasses import fields, replace
from datetime import date, datetime, time
from decimal import Decimal
import json
from pathlib import Path
import sqlite3
from zlib import crc32
from time import monotonic

from . import trading_calendar as calendar
from .automation_execution import PaperExecution
from .automation_hedge import DeltaHedge
from .automation_roll import RollPolicy
from .automation_fno import FnoExecution, Contract, Route
from .automation_live import LiveExecution
from .automation_multileg import BasketExecution, Leg, Position
from .automation_protection import PremiumProtection, Protection
from .automation_reentry import Reentry
from .automation_risk import Limits, RiskGuard
from .automation_sizing import EntrySizing
from .exceptions import ValidationError
from .loss_guard import Trail
from .orders import OrderPreview
from .order_safety import _WINDOW

_VERSION = 1
_EXECUTIONS = (PaperExecution, FnoExecution, BasketExecution)
_BOOK = ("orders", "pending", "journal", "realized", "open_costs", "fill_day", "day_start", "carried")


def _types():
    from .automation import StrategyDefinition, StrategyConfig, _Registration, _Schedule, _Confirmation
    return {cls.__name__: cls for cls in (
        StrategyDefinition, StrategyConfig, _Registration, _Schedule, _Confirmation, Reentry,
        *_EXECUTIONS, RollPolicy, DeltaHedge, Protection, PremiumProtection, EntrySizing, Contract, Route, Leg, Position, Limits, Trail, OrderPreview)}


def _encode(value, types):
    if value is None or type(value) in (str, int, bool, float):
        return value
    if isinstance(value, datetime):
        return ["datetime", value.isoformat()]
    if isinstance(value, (date, time)):
        return [type(value).__name__, value.isoformat()]
    if isinstance(value, Decimal):
        return ["decimal", str(value)]
    if type(value) in (tuple, list, set, frozenset):
        return [type(value).__name__, [_encode(x, types) for x in value]]
    if isinstance(value, dict):
        return ["map", [[_encode(k, types), _encode(v, types)] for k, v in value.items()]]
    if type(value) in types.values():
        # Never follow a client reference into sessions, secrets, sockets or handlers.
        return [type(value).__name__, {f.name: _encode(getattr(value, f.name), types)
                                      for f in fields(value) if f.name != "client"}]
    raise ValidationError(f"Unsupported checkpoint value: {type(value).__name__}.")


def _decode(value, types, client):
    if value is None or type(value) in (str, int, bool, float):
        return value
    tag, data = value
    def read(item):
        return _decode(item, types, client)
    if tag == "map":
        return {read(k): read(v) for k, v in data}
    if tag in ("tuple", "list", "set", "frozenset"):
        return {"tuple": tuple, "list": list, "set": set, "frozenset": frozenset}[tag](map(read, data))
    if tag in ("datetime", "time", "date"):
        return {"datetime": datetime, "date": date, "time": time}[tag].fromisoformat(data)
    if tag == "decimal":
        return Decimal(data)
    cls = types[tag]
    kwargs = {k: read(v) for k, v in data.items()}
    if cls in _EXECUTIONS:
        kwargs["client"] = client
    return cls(**kwargs)


class _Store:
    def __init__(self, path):
        self.path = Path(path).expanduser().absolute()
        self.version = 0
        self.failed = False

    def write(self, snapshot):
        if self.failed:
            raise ValidationError("Checkpoint unavailable. Recover from the last committed state.")
        try:
            payload = json.dumps(_encode(snapshot, _types()), allow_nan=False, separators=(",", ":"))
            checksum = crc32(payload.encode())
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("PRAGMA synchronous=FULL")
                db.execute("BEGIN IMMEDIATE")
                if not self.version:
                    db.execute("CREATE TABLE strategy_checkpoint (id INTEGER PRIMARY KEY, format INTEGER, "
                               "revision INTEGER, payload TEXT, checksum INTEGER)")
                    db.execute("INSERT INTO strategy_checkpoint VALUES (1, ?, 1, ?, ?)", (_VERSION, payload, checksum))
                elif db.execute("UPDATE strategy_checkpoint SET revision=revision+1, payload=?, checksum=? "
                                "WHERE id=1 AND revision=? AND format=?",
                                (payload, checksum, self.version, _VERSION)).rowcount != 1:
                    raise ValidationError("Stale strategy writer. Restore the latest checkpoint.")
            self.version += 1
        except ValidationError:
            self.failed = True
            raise
        except (sqlite3.Error, ValueError, TypeError, RecursionError) as exc:
            self.failed = True
            raise ValidationError("Cannot commit strategy checkpoint. Recover before continuing.") from exc

    def read(self, client):
        try:
            with closing(sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True)) as db:
                fmt, version, payload, checksum = db.execute(
                    "SELECT format, revision, payload, checksum FROM strategy_checkpoint WHERE id=1").fetchone()
            if fmt != _VERSION or type(version) is not int or version < 1:
                raise ValidationError("Unsupported strategy checkpoint version.")
            if crc32(payload.encode()) != checksum:
                raise ValidationError("Damaged strategy checkpoint.")
            self.version = version
            return _decode(json.loads(payload), _types(), client)
        except ValidationError:
            raise
        except (sqlite3.Error, ValueError, TypeError, KeyError, AttributeError, ArithmeticError, RecursionError) as exc:
            raise ValidationError("Invalid or missing strategy checkpoint.") from exc


def _paper_snapshot(client):
    with client._mode_lock, client._stream.ticks.condition:
        book = client._stream.ticks.paper
        return deepcopy(dict(book={k: getattr(book, k) for k in _BOOK},
                             ledger=str(client._capital.path) if client._capital.path else None,
                             recent={k: (stamp + _WINDOW - monotonic(), oid)
                                     for k, (stamp, oid) in client._order_safety.recent.items()
                                     if k[0] == "PAPER" and stamp + _WINDOW > monotonic()},
                             capital=client._capital.memory.get("PAPER"),
                             limits=client._trade_limits.memory.get("PAPER"),
                             daily=client._daily_limits.memory.get("PAPER"),
                             killed="PAPER" in client._kill.stopped,
                             keys={k: v for k, v in client._order_safety.keys.items() if k[0] == "PAPER"}))


def _paper_restore(client, data, claim):
    from .client import BreezeX
    if not isinstance(client, BreezeX) or client.get_trading_mode() != "PAPER":
        raise ValidationError("Restore paper state with a fresh PAPER client.")
    book = client._stream.ticks.paper
    stores = (client._capital, client._trade_limits, client._daily_limits)
    if (book.orders or book.journal or book.open_costs or client._order_safety.keys
            or any("PAPER" in s.memory for s in stores) or client._kill.timer or client._kill.running):
        raise ValidationError("Use an empty PAPER client to avoid overwriting existing state.")
    if data["ledger"] != (str(client._capital.path) if client._capital.path else None):
        raise ValidationError("Use the original capital ledger configuration.")
    if set(data["book"]) != set(_BOOK):
        raise ValidationError("Incomplete PAPER book.")
    for oid, row in data["book"]["orders"].items():
        if row["order_id"] != oid or row["order"].trading_mode != "PAPER" or not oid.startswith("PAPER-"):
            raise ValidationError("Invalid PAPER order in checkpoint.")
    recent = {k: (monotonic() - _WINDOW + remaining, oid)
              for k, (remaining, oid) in data["recent"].items()}
    # Claim the database revision before touching the supplied client's state.
    claim()
    client._order_safety.recent.update(recent)
    for k in _BOOK:
        setattr(book, k, data["book"][k])
    for store, name in zip(stores, ("capital", "limits", "daily")):
        if data[name] is not None:
            store.memory["PAPER"] = data[name]
    if data["killed"]:
        client._kill.stopped.add("PAPER")
    client._order_safety.keys.update(data["keys"])


class PersistenceMixin:
    def save_state(self, path=None):
        """Enable autosave to a new file or flush the current checkpoint."""
        with self._lock:
            if self._store is None:
                if path is None:
                    raise ValidationError("Supply a new SQLite checkpoint path.")
                store = _Store(path)
                if store.path.exists():
                    raise ValidationError("Checkpoint path exists. Use restore_state() or a new path.")
                self._store = store
                try:
                    self._checkpoint()
                except Exception:
                    self._store = self._paper_client = None
                    raise
            else:
                if path is not None and _Store(path).path != self._store.path:
                    raise ValidationError("This engine is already attached to a checkpoint.")
                self._checkpoint()
            return self._store.version

    def get_recovery_status(self):
        with self._lock:
            return dict(enabled=self._store is not None, revision=self._store.version if self._store else 0,
                        failed=bool(self._store and (self._store.failed or self._write_pending)), live=deepcopy(self._recovery))

    def acknowledge_live_recovery(self, name, *, reconciled=False):
        """Release the local hold only after independent broker reconciliation. Never arm LIVE."""
        with self._lock:
            key = self._registration(name).definition.name.casefold()
            if reconciled is not True or key not in self._recovery:
                raise ValidationError("Confirm reconciliation of the restored LIVE strategy.")
            record = self._strategies[key]
            self._strategies[key] = replace(record, protective_exit_at=calendar._now(),
                                             confirmation=record.fresh_confirmation())
            del self._recovery[key]
            self._checkpoint()

    def _check_storage(self):
        with self._lock:
            if self._store and (self._store.failed or self._write_pending):
                raise ValidationError("Recovery required before further execution.")

    def _before_live(self, definition, order, event):
        if self._store:
            intent = dict(key=definition.name.casefold(), symbol=order.tradingsymbol,
                          exchange=order.exchange, side=order.transaction_type, quantity=order.quantity,
                          price=order.price, trigger=event["trigger"], at=calendar._now())
            self._checkpoint(intent)
            self._write_pending = intent

    def _checkpoint(self, intent=None):
        if self._store is None:
            return
        self._check_storage()
        records, recovery = {}, self._recovery.copy()
        for key, record in self._strategies.items():
            execution = record.execution
            if isinstance(execution, LiveExecution):
                recovery[key] = dict(execution.snapshot(), prior_orders=execution.prior_orders, symbol=record.definition.symbol,
                                     protection=execution.protection, intent=intent if intent and intent["key"] == key else None)
                config = replace(record.definition.config, mode="PAPER")
                record = replace(record, definition=replace(record.definition, config=config), execution=None)
            elif execution:
                self._track_paper(execution.client)
            records[key] = record
        guards = {}
        for key, guard in self._risk_guards.items():
            self._track_paper(guard.client)
            guards[key] = (guard.limits, guard.day, guard.peak, guard.breach)
        self._store.write(dict(initial=self._initial_config, config=self._config, watchlists=self._watchlists,
                               journal=list(self._journal), records=records, recovery=recovery, guards=guards, owners=self._entry_owners,
                               paper=_paper_snapshot(self._paper_client) if self._paper_client else None))

    def _track_paper(self, client):
        if self._store is not None:
            if self._paper_client is not None and self._paper_client is not client:
                raise ValidationError("Use one PAPER client per checkpoint.")
            self._paper_client = client

    @classmethod
    def restore_state(cls, path, *, client=None):
        """Claim the checkpoint, restore a stopped engine and never reconnect or submit orders."""
        from .automation import _Registration, StrategyConfig
        store = _Store(path)
        data = store.read(client)
        engine = cls()
        try:
            if not all(isinstance(data[k], StrategyConfig) for k in ("initial", "config")):
                raise ValidationError("Invalid saved configuration.")
            engine._initial_config, engine._config = data["initial"], data["config"]
            engine._entry_owners, engine._watchlists = data["owners"], data["watchlists"]
            engine._recovery = data["recovery"]
            engine._init_journal(data.get("journal", ()))
            for key, r in data["records"].items():
                if (not isinstance(r, _Registration) or r.definition.name.casefold() != key
                        or r.status not in ("REGISTERED", "DISABLED", "RUNNING", "PAUSED", "STOPPED")
                        or r.definition.config.mode != "PAPER" or
                        (r.execution and (not isinstance(r.execution, _EXECUTIONS) or data["paper"] is None))):
                    raise ValidationError("Invalid strategy registration in checkpoint.")
                engine._strategies[key] = replace(r, status="DISABLED" if r.status == "DISABLED" else "STOPPED")
            for key, (limits, day, peak, breach) in data["guards"].items():
                guard = RiskGuard(client, limits)
                guard.day, guard.peak, guard.breach = day, peak, breach
                engine._risk_guards[key] = guard
            if data["paper"] is not None:
                from .client import BreezeX
                if not isinstance(client, BreezeX):
                    raise ValidationError("Restore with a fresh PAPER client.")
                with client._mode_lock, client._stream.ticks.condition:
                    _paper_restore(client, data["paper"], lambda: store.write(data))
                engine._paper_client = client
            else:
                if engine._risk_guards:
                    raise ValidationError("Risk guards require a PAPER snapshot.")
                store.write(data)
            engine._store = store
            return engine
        except ValidationError:
            raise
        except (ValueError, AttributeError, KeyError, TypeError) as exc:
            raise ValidationError("Incomplete strategy checkpoint.") from exc
