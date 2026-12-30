"""Strategy registration, signal dispatch and explicit PAPER and LIVE execution."""
from collections import defaultdict
from copy import deepcopy
from dataclasses import InitVar, asdict, dataclass, fields, replace
from datetime import date, datetime, time, timedelta
from threading import Event
from time import monotonic

from . import automation_signals, trading_calendar as calendar
from .automation_execution import PaperExecution
from .automation_alerts import AlertMixin
from .automation_monitor import MonitorMixin, Runtime
from .automation_journal import JournalMixin
from .automation_live import LiveExecution, connection_stamp
from .automation_reconciliation import compare, restored_execution
from .automation_fno import FnoExecution, Route
from .automation_hedge import DeltaHedge, HEDGE
from .automation_roll import RollPolicy
from .automation_multileg import BasketExecution, configure_legs
from .automation_parallel import MultiStrategyMixin
from .automation_protection import PremiumProtection, Protection
from .automation_sizing import EntrySizing
from .automation_reentry import Reentry
from .automation_risk import StrategyRiskMixin
from .automation_state import PersistenceMixin
from .exceptions import InvalidTimeframeError, ValidationError
from .indicators import IndicatorEngine
from .live_candles import timeframe as parse_timeframe
from .quotes import validate as validate_age
from .symbol_mapper import normalize
from .watchlists import WatchlistMixin


def _choice(value, field, options):
    if not isinstance(value, str) or value.strip().upper() not in options:
        raise ValidationError(f"Choose {field} from {', '.join(options)}.")
    return value.strip().upper()


@dataclass(frozen=True, slots=True)
class StrategyConfig:
    """Validated engine defaults. DAY and integer minute intervals round-trip."""

    mode: str = "PAPER"
    timeframe: int | str = 5
    trigger: str = "CANDLE_CLOSE"
    warmup_bars: int = 0
    max_age_seconds: int | float = 60

    confirm_live: InitVar[bool] = False

    def __post_init__(self, confirm_live):
        mode = _choice(self.mode, "mode", ("PAPER", "LIVE"))
        if type(confirm_live) is not bool or confirm_live != (mode == "LIVE"):
            raise ValidationError("LIVE requires explicit confirmation on an execution binding.")
        trigger = _choice(self.trigger, "trigger", ("CANDLE_CLOSE", "TICK"))
        if type(self.timeframe) not in (int, str):
            raise InvalidTimeframeError("Use 1–375 minutes or DAY.")
        interval = parse_timeframe(str(self.timeframe).strip())
        if type(self.warmup_bars) is not int or self.warmup_bars < 0:
            raise ValidationError("Use a nonnegative integer warmup_bars.")
        validate_age(self.max_age_seconds, True)
        object.__setattr__(self, "mode", mode)
        object.__setattr__(self, "trigger", trigger)
        object.__setattr__(self, "timeframe", "DAY" if interval == 1440 else interval)


_SETTINGS = frozenset(field.name for field in fields(StrategyConfig))


def _updated(config, changes):
    unknown = changes.keys() - _SETTINGS
    if unknown:
        raise ValidationError(f"Unknown strategy settings: {', '.join(sorted(unknown))}.")
    return replace(config, **changes)


@dataclass(frozen=True, slots=True)
class StrategyDefinition:
    """A strategy description with its own configuration snapshot."""

    name: str
    symbol: str
    config: StrategyConfig
    exchange: str | None = None
    index_expiry: date | str | None = None
    cas: bool = False

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValidationError("Supply a nonempty strategy name.")
        if not isinstance(self.config, StrategyConfig):
            raise ValidationError("Supply a StrategyConfig.")
        object.__setattr__(self, "name", self.name.strip())
        object.__setattr__(self, "symbol", normalize(self.symbol))
        if self.exchange is not None:
            exchange = _choice(self.exchange, "exchange", ("NSE", "INDEX", "NFO"))
            object.__setattr__(self, "exchange", exchange)
        if type(self.cas) is not bool or (self.cas and (self.exchange or "NSE") != "NSE"):
            raise ValidationError("Use a boolean cas flag for NSE cash only.")
        if self.index_expiry is not None:
            if self.exchange != "NFO":
                raise ValidationError("Use index_expiry only with exchange='NFO'.")
            expiry = calendar._local(self.index_expiry).date()
            if not calendar.is_trading_day(expiry):
                raise ValidationError("Supply a listed index expiry on a trading day.")
            object.__setattr__(self, "index_expiry", expiry)


def _key(name):
    if not isinstance(name, str) or not name.strip():
        raise ValidationError("Supply a nonempty strategy name.")
    return name.strip().casefold()


@dataclass(frozen=True, slots=True)
class _Schedule:
    times: tuple[time, ...] = ()
    interval_minutes: int | None = None
    start_time: time | None = None
    end_time: time | None = None

    def due(self, minute, opening):
        clock = minute.time()
        if self.times:
            return clock in self.times
        start = self.start_time or opening.time()
        if clock < start or (self.end_time is not None and clock >= self.end_time):
            return False
        elapsed = (clock.hour - start.hour) * 60 + clock.minute - start.minute
        return elapsed % self.interval_minutes == 0


def _schedule(times, interval_minutes, start_time, end_time):
    if times is not None:
        if any(v is not None for v in (interval_minutes, start_time, end_time)):
            raise ValidationError("Choose fixed times or a recurring interval.")
        if isinstance(times, (str, time)):
            times = [times]
        if not isinstance(times, (list, tuple)) or not times or None in times:
            raise ValidationError("Supply one or more IST times.")
        return _Schedule(times=tuple(sorted({calendar._ist_time(t) for t in times})))
    if type(interval_minutes) is not int or not 1 <= interval_minutes <= 1440:
        raise ValidationError("Supply times or an interval of 1–1440 whole minutes.")
    start, end = calendar._ist_time(start_time), calendar._ist_time(end_time)
    if start is not None and end is not None and start >= end:
        raise ValidationError("start_time must precede end_time on the same day.")
    return _Schedule(interval_minutes=interval_minutes, start_time=start, end_time=end)


@dataclass(frozen=True, slots=True)
class _Confirmation:
    observations: int
    suppress_duplicates: bool
    session: date | None = None
    candidate: str | None = None
    count: int = 0
    last_emitted: str | None = None

    def observe(self, signal, day, gap):
        last = self.last_emitted if self.session == day else None
        candidate = signal if signal in ("BUY", "SELL") else None
        consecutive = not gap and self.session == day and self.candidate == candidate
        count = (self.count + 1 if consecutive else 1) if candidate else 0
        emit = count >= self.observations and (not self.suppress_duplicates or candidate != last)
        return replace(self, session=day, candidate=candidate, count=count,
                       last_emitted=candidate if emit else last), emit


@dataclass(frozen=True, slots=True)
class _Registration:
    definition: StrategyDefinition
    status: str = "REGISTERED"
    revision: int = 1
    schedule: _Schedule | None = None
    last_slot: datetime | None = None
    rules: dict | None = None
    last_candle: datetime | None = None
    last_tick: tuple | None = None
    confirmation: _Confirmation | None = None
    execution: PaperExecution | BasketExecution | LiveExecution | None = None
    protective_exit_at: datetime | None = None
    reentry: Reentry = Reentry()

    def fresh_confirmation(self):
        if self.confirmation is not None:
            return _Confirmation(self.confirmation.observations, self.confirmation.suppress_duplicates)


_ALL = object()
_ACTIVE = {"RUNNING", "PAUSED"}
_TRANSITIONS = {
    "start": ({"REGISTERED", "STOPPED"}, "RUNNING"),
    "pause": ({"RUNNING"}, "PAUSED"),
    "resume": ({"PAUSED"}, "RUNNING"),
    "stop": (_ACTIVE, "STOPPED"),
}


def _require_inactive(record):
    if record.status in _ACTIVE:
        raise ValidationError("Stop the strategy before changing its registration.")


class StrategyEngine(MonitorMixin, AlertMixin, JournalMixin, PersistenceMixin, StrategyRiskMixin, MultiStrategyMixin, WatchlistMixin, IndicatorEngine, calendar.TradingCalendarMixin):
    """Manage offline strategies and manually step through running definitions."""

    def __init__(self, *, mode="PAPER", timeframe=5, trigger="CANDLE_CLOSE",
                 warmup_bars=0, max_age_seconds=60):
        super().__init__()
        self._initial_config = StrategyConfig(mode=mode, timeframe=timeframe, trigger=trigger,
                                              warmup_bars=warmup_bars, max_age_seconds=max_age_seconds)
        self._config = self._initial_config
        self._store = self._paper_client = self._write_pending = None
        self._recovery = {}
        self._checks = {}
        self._runtime = defaultdict(Runtime)
        self._alerts = {}
        self._init_journal()
        self._watchlists = {}
        self._strategies: dict[str, _Registration] = {}
        self._cycle_active = False
        self._scheduler_stop = None
        self._risk_guards = {}
        self._entry_owners = {}
        self._multi_status = {}
        self._multi_running = False

    def get_strategy_config(self):
        """Return a detached dictionary of the active defaults."""
        with self._lock:
            return asdict(self._config)

    def configure_strategy(self, **changes):
        """Validate the entire update before replacing defaults for future definitions."""
        with self._lock:
            self._config = _updated(self._config, changes)
            self._checkpoint()
            return asdict(self._config)

    def reset_strategy_config(self):
        """Restore the constructor settings without changing existing definitions."""
        with self._lock:
            self._config = self._initial_config
            self._checkpoint()
            return asdict(self._config)

    def build_strategy(self, name, symbol, *, exchange=None, index_expiry=None, cas=False, **overrides):
        """Build a detached definition. No registration or market lookup occurs."""
        with self._lock:
            settings = _updated(self._config, overrides)
        return StrategyDefinition(name=name, symbol=symbol, exchange=exchange, config=settings,
                                  index_expiry=index_expiry, cas=cas)

    def _registration(self, name):
        """Look up a registration while holding the engine lock."""
        record = self._strategies.get(_key(name))
        if record is None:
            raise ValidationError("Unknown strategy name.")
        return record

    def register_strategy(self, definition):
        """Register a previously built definition without starting execution."""
        if not isinstance(definition, StrategyDefinition):
            raise ValidationError("Supply a StrategyDefinition from build_strategy().")
        if definition.config.mode != "PAPER":
            raise ValidationError("Register in PAPER mode before binding LIVE execution.")
        key = _key(definition.name)
        with self._lock:
            if key in self._strategies:
                raise ValidationError("Strategy name already registered.")
            self._strategies[key] = _Registration(definition)
            self._record(definition, "LIFECYCLE", "REGISTERED")
            self._checkpoint()
        return definition

    def create_strategy(self, name, symbol, *, exchange=None, index_expiry=None, cas=False, **overrides):
        """Build and register a strategy using the current defaults."""
        with self._lock:
            definition = self.build_strategy(name, symbol, exchange=exchange, index_expiry=index_expiry,
                                             cas=cas, **overrides)
            return self.register_strategy(definition)

    def get_strategy(self, name):
        """Return the current immutable definition."""
        with self._lock:
            return self._registration(name).definition

    def list_strategies(self):
        """Return a snapshot of definitions in registration order."""
        with self._lock:
            return [record.definition for record in self._strategies.values()]

    def get_strategy_status(self, name):
        """Return a detached status snapshot for one registration."""
        with self._lock:
            record = self._registration(name)
            return dict(name=record.definition.name, status=record.status, revision=record.revision)

    def update_strategy(self, name, **changes):
        """Atomically replace symbol, exchange or configuration fields, retaining status."""
        with self._lock:
            record = self._registration(name)
            _require_inactive(record)
            if _key(name) in self._recovery:
                raise ValidationError("Reconcile restored LIVE orders before changing the definition.")
            current = record.definition
            symbol = changes.pop("symbol", current.symbol)
            exchange = changes.pop("exchange", current.exchange)
            updated = replace(current, symbol=symbol, exchange=exchange,
                              cas=changes.pop("cas", current.cas),
                              index_expiry=changes.pop("index_expiry", current.index_expiry),
                              config=_updated(current.config, changes))
            if updated != current:
                if record.execution:
                    raise ValidationError("Clear automatic execution before changing the definition.")
                if record.rules and "timeframes" in record.rules:
                    automation_signals.validate_frames(updated.config.timeframe, record.rules["timeframes"])
                self._strategies[_key(name)] = replace(record, definition=updated,
                                                       confirmation=record.fresh_confirmation(),
                                                       revision=record.revision + 1, last_candle=None, last_tick=None,
                                                       protective_exit_at=None)
                self._checkpoint()
            return updated

    def _set_registration_status(self, name, status):
        with self._lock:
            record = self._registration(name)
            _require_inactive(record)
            if status == "REGISTERED" and record.status != "DISABLED":
                return self.get_strategy_status(name)
            if record.status != status:
                self._record(record.definition, "LIFECYCLE", status)
                self._strategies[_key(name)] = replace(record, status=status,
                                                       revision=record.revision + 1)
                self._checkpoint()
            return self.get_strategy_status(name)

    def disable_strategy(self, name):
        """Keep the definition registered but mark it disabled."""
        return self._set_registration_status(name, "DISABLED")

    def enable_strategy(self, name):
        """Restore registration eligibility without starting the strategy."""
        return self._set_registration_status(name, "REGISTERED")

    def unregister_strategy(self, name):
        """Remove and return the definition so it can be registered again."""
        with self._lock:
            record = self._registration(name)
            _require_inactive(record)
            if record.execution:
                raise ValidationError("Clear automatic execution before unregistering.")
            if _key(name) in self._recovery:
                raise ValidationError("Reconcile restored LIVE orders before unregistering.")
            if _key(name) in self._risk_guards:
                raise ValidationError("Clear strategy risk limits before unregistering.")
            self._checks.pop(_key(name), None)
            self._record(record.definition, "LIFECYCLE", "UNREGISTERED")
            self._runtime.pop(_key(name), None)
            del self._strategies[_key(name)]
            self._checkpoint()
            return record.definition

    def _control(self, action, name):
        allowed, target = _TRANSITIONS[action]
        with self._lock:
            if name is _ALL:
                selected = [r for r in self._strategies.values() if r.status in allowed]
            else:
                record = self._registration(name)
                if record.status == target:
                    return self.get_strategy_status(name)
                if record.status not in allowed:
                    raise ValidationError(f"Cannot {action} a strategy in {record.status} state.")
                selected = [record]
            if action in ("start", "resume") and any(_key(r.definition.name) in self._recovery for r in selected):
                raise ValidationError("Reconcile restored LIVE orders before starting.")
            changed = []
            for record in selected:
                label = record.definition.name
                confirmation = record.confirmation
                if confirmation and target in ("STOPPED", "PAUSED"):
                    confirmation = replace(confirmation, candidate=None, count=0)
                self._strategies[_key(label)] = replace(record, status=target, confirmation=confirmation,
                                                        revision=record.revision + 1)
                self._record(record.definition, "LIFECYCLE", target)
                changed.append(self.get_strategy_status(label))
            if changed:
                self._checkpoint()
            return changed if name is _ALL else changed[0]

    def start(self, name=_ALL):
        """Start registered or stopped strategies. Paused entries require resume()."""
        return self._control("start", name)

    def pause(self, name=_ALL):
        """Pause running strategies without interrupting a callback already dispatched."""
        return self._control("pause", name)

    def resume(self, name=_ALL):
        """Resume paused strategies."""
        return self._control("resume", name)

    def stop(self, name=_ALL):
        """Stop running or paused strategies, retaining their definitions."""
        return self._control("stop", name)

    def get_market_status(self, name, at=None):
        """Return scheduled hours and lifecycle eligibility for a registered strategy."""
        with self._lock:
            record = self._registration(name)
            definition = record.definition
            exchange = definition.exchange or "NSE"
            when = calendar._local(at)
            day = when.date()
            trading = calendar.is_trading_day(day)
            expiry = definition.index_expiry
            expired = expiry is not None and day > expiry
            opening = closing = None
            if trading and not expired:
                opening = datetime.combine(day, calendar.session_open(day), calendar.IST)
                closing = datetime.combine(day, calendar.session_close(day, exchange, expiry,
                                                                        definition.cas), calendar.IST)
            if expired:
                state = "EXPIRED"
            elif not trading:
                state = "NON_TRADING_DAY"
            elif when < opening:
                state = "BEFORE_OPEN"
            elif when >= closing:
                state = "AFTER_CLOSE"
            else:
                state = "OPEN"
            return dict(name=definition.name, exchange=exchange, at=when, is_trading_day=trading,
                        opens_at=opening, closes_at=closing, market_state=state,
                        is_market_open=state == "OPEN", status=record.status,
                        eligible=record.status == "RUNNING" and state == "OPEN")

    def schedule_strategy(self, name, *, times=None, interval_minutes=None, start_time=None, end_time=None):
        """Replace the daily schedule of an inactive strategy. All times use IST."""
        schedule = _schedule(times, interval_minutes, start_time, end_time)
        with self._lock:
            record = self._registration(name)
            _require_inactive(record)
            if record.schedule != schedule:
                self._strategies[_key(name)] = replace(record, schedule=schedule, revision=record.revision + 1)
                self._checkpoint()
            return self.get_strategy_schedule(name)

    def get_strategy_schedule(self, name):
        """Return a detached schedule and the most recent claimed IST minute."""
        with self._lock:
            record = self._registration(name)
            if record.schedule is None:
                return None
            return dict(asdict(record.schedule), last_slot=record.last_slot)

    def clear_strategy_schedule(self, name):
        """Remove the schedule without resetting the registration's duplicate guard."""
        with self._lock:
            record = self._registration(name)
            _require_inactive(record)
            if record.schedule is not None:
                self._strategies[_key(name)] = replace(record, schedule=None, revision=record.revision + 1)
                self._checkpoint()

    def run_pending(self, callback, *, at=None):
        """Dispatch only running, scheduled strategies due in the current market minute."""
        return self._run_cycle(callback, market_only=True, at=at, scheduled=True)

    def run_scheduler(self, callback, *, poll_seconds=1):
        """Poll synchronously until stop_scheduler(), interruption or a callback error."""
        self._poll(callback, poll_seconds, scheduled=True)

    def run_signal_cycle(self, client, callback):
        """Dispatch newly evaluated candle and tick events once per registration."""
        return self._run_cycle(callback, market_only=True, at=None, signal_client=client, signals=True)

    def run_signal_loop(self, client, callback, *, poll_seconds=1):
        """Poll subscribed market data until stop_scheduler() or a callback error."""
        self._poll(callback, poll_seconds, signal_client=client, signals=True)

    def _poll(self, callback, poll_seconds, **options):
        if type(poll_seconds) not in (int, float) or not 0 < poll_seconds <= 60:
            raise ValidationError("Use a polling interval above zero and at most 60 seconds.")
        stop = Event()
        with self._lock:
            if self._scheduler_stop is not None or self._cycle_active:
                raise ValidationError("A scheduler or strategy cycle is already in progress.")
            self._scheduler_stop = stop
        try:
            while not stop.is_set():
                self._run_cycle(callback, market_only=True, at=None, stop=stop, **options)
                if stop.wait(poll_seconds):
                    break
        finally:
            with self._lock:
                self._scheduler_stop = None

    def stop_scheduler(self):
        """Wake the polling loop and skip pending callbacks. Strategy states are retained."""
        with self._lock:
            if self._scheduler_stop is not None:
                self._scheduler_stop.set()

    def run_market_cycle(self, callback, *, at=None):
        """Dispatch running strategies only during scheduled trading hours."""
        return self._run_cycle(callback, market_only=True, at=at)

    def run_once(self, callback):
        """Call callback(definition) for each still-running entry in a single registry snapshot."""
        return self._run_cycle(callback, market_only=False, at=None)

    def _run_cycle(self, callback, *, market_only, at, scheduled=False, stop=None,
                   signals=False, signal_client=None):
        if not callable(callback):
            raise ValidationError("Supply a callable strategy handler.")
        if signals and signal_client is None:
            raise ValidationError("Supply a subscribed BreezeX client.")
        with self._lock:
            if market_only and at is not None:
                at = calendar._local(at)
                calendar.is_trading_day(at)
            if self._cycle_active or self._scheduler_stop is not stop:
                raise ValidationError("A strategy cycle is already in progress.")
            pending = [(key, r) for key, r in self._strategies.items() if r.status == "RUNNING"
                       and (not scheduled or r.schedule is not None) and (not signals or r.rules is not None)]
            if signals and any(r.execution and r.execution.client is not signal_client for _, r in pending):
                raise ValidationError("Use the client bound to automatic execution.")
            self._cycle_active = True
        try:
            results = {}
            for key, record in pending:
                item = self._dispatch_strategy(key, record, callback, market_only=market_only, at=at,
                                               scheduled=scheduled, stop=stop, signals=signals,
                                               signal_client=signal_client)
                if item is not None:
                    results[item[0]] = item[1]
                if stop is not None and stop.is_set():
                    break
            return results
        finally:
            with self._lock:
                self._cycle_active = False

    def _dispatch_strategy(self, key, record, callback, **options):
        with self._lock:
            if self._strategies.get(key) is not record:
                return None
            runtime = self._runtime[key]
            runtime.begin()
        outcome = error = None
        try:
            outcome = self._dispatch_once(key, record, callback, **options)
            return outcome
        except Exception as exc:
            error = type(exc).__name__
            with self._lock:
                self._record(record.definition, "ERROR", "FAILED", error_type=type(exc).__name__)
                if self._store and not self._store.failed and not self._write_pending:
                    self._checkpoint()
            raise
        finally:
            with self._lock:
                runtime.finish(outcome, error)

    def _dispatch_once(self, key, record, callback, *, market_only, at, scheduled, stop,
                           signals, signal_client):
        """Claim at most one event under the shared guards, then call user code without the lock."""
        self._check_storage()
        if signals and isinstance(record.execution, LiveExecution):
            with self._lock:
                if self._strategies.get(key) is not record or (stop and stop.is_set()):
                    return None
                record.execution.check_mode()
                pending = record.execution.pending_id
                stamp = connection_stamp(signal_client, poll=True)
                last, retry = self._checks.get(key, ({}, 0))
                status = last.get("status")
                if status in ("CONFLICT", "UNKNOWN"):
                    return None
                if not stamp:
                    if status != "DISCONNECTED":
                        self._record(record.definition, "RECONCILIATION", "DISCONNECTED")
                        self._checkpoint()
                    self._checks[key] = (dict(status="DISCONNECTED"), 0)
                    return None
                if stamp != record.execution.connection or status not in (None, "MATCHED"):
                    if monotonic() < retry:
                        return None
                    update = self._reconcile(key, record, record.execution, False, stamp)
                    pending = True
                elif pending:
                    update = self._refresh_live(key, record)
                elif record.execution.status == "UNKNOWN":
                    raise ValidationError("Unknown LIVE outcome. Reconcile with the broker before continuing.")
            if pending:
                if update is None:
                    return None
                return record.definition.name, callback(update)
        with self._lock:
            # Replaced registrations, including stop/restart, wait until the next cycle.
            if self._strategies.get(key) is not record:
                return None
            if stop is not None and stop.is_set():
                return None
            if market_only:
                market = self.get_market_status(key, at)
                if not market["eligible"]:
                    # The derivative session can extend beyond the underlying session.
                    if not (signals and isinstance(record.execution, (FnoExecution, BasketExecution))
                            and record.execution.active):
                        return None
            event = None
            risk = None
            if signals and record.execution:
                _, risk = self._check_risk(key)
            if signals and record.execution and record.execution.entry_id:
                if isinstance(record.execution, LiveExecution):
                    try:
                        execution, event, closed = record.execution.monitor(record.definition, risk, self._before_live)
                    except ValidationError as error:
                        if str(error) == "STALE_QUOTE":
                            return None
                        raise
                    self._write_pending = None
                else:
                    execution, event, closed = record.execution.monitor(record.definition, risk)
                if closed is not None:
                    # Ignore observations already visible when a manual exit was detected.
                    cutoff = closed if event else market["at"]
                    record = replace(record, protective_exit_at=cutoff, reentry=record.reentry.exited(closed),
                                     confirmation=record.fresh_confirmation())
                if event:
                    self._record_signal(record.definition, event)
                if execution != record.execution or event:
                    record = replace(record, execution=execution)
                    self._strategies[key] = record
                    self._checkpoint()
                premium = getattr(execution, "premium_protection", None)
                if not event and (risk or closed or (execution.protection and execution.protection.triggered)
                                  or (premium and premium.triggered)
                                  or (isinstance(execution, BasketExecution) and execution.leg_triggered)):
                    return None
            if market_only and not market["eligible"] and event is None:
                return None
            if event is None and (scheduled or (signals and record.schedule is not None)):
                slot = market["at"].replace(second=0, microsecond=0)
                if record.last_slot is not None and slot <= record.last_slot:
                    return None
                if not record.schedule.due(slot, market["opens_at"]):
                    return None
                if not signals:
                    self._strategies[key] = replace(record, last_slot=slot)
                    self._checkpoint()
        if signals:
            if event is None:
                event = self._claim_signal(key, record, signal_client, stop)
            if (isinstance(record.execution, BasketExecution)
                    and (record.execution.rolling or record.execution.hedge)
                    and record.execution.active and (event is None or
                    (event.get("execution", {}).get("status") == "SKIPPED" and event["signal"] != "SELL"))):
                update = self._maintain_basket(key, record, stop)
                if update:
                    event = update
            if event is None:
                return None
            return record.definition.name, callback(event)
        return record.definition.name, callback(record.definition)

    def set_reentry_rules(self, name, *, allow_reentry=True, cooldown_seconds=0, max_trades=None):
        """Replace entry rules without resetting daily fills or the last exit timestamp."""
        with self._lock:
            record = self._registration(name)
            _require_inactive(record)
            policy = record.reentry.configure(allow_reentry, cooldown_seconds, max_trades)
            if policy != record.reentry:
                self._strategies[_key(name)] = replace(record, reentry=policy, revision=record.revision + 1)
                self._checkpoint()
            return self.get_reentry_status(name)

    def get_reentry_status(self, name):
        """Return the strategy's entry guard status independently of other order checks."""
        with self._lock:
            return self._registration(name).reentry.snapshot(calendar._now())

    def clear_reentry_rules(self, name):
        """Remove the entry restrictions and retain fill history."""
        return self.set_reentry_rules(name)

    def set_auto_execution(self, name, client, *, quantity=None, allocation_percent=None,
                           risk_percent=None, max_quantity=None, cost_per_unit=None,
                           mode="PAPER", confirm_live=False):
        """Bind an exact symbol. LIVE requires explicit confirmation and fixed units."""
        mode = _choice(mode, "mode", ("PAPER", "LIVE"))
        if type(confirm_live) is not bool or confirm_live != (mode == "LIVE"):
            raise ValidationError("Set confirm_live=True only for LIVE execution.")
        sizing = None
        if allocation_percent is not None or risk_percent is not None:
            if quantity is not None:
                raise ValidationError("Choose fixed quantity or dynamic allocation.")
            sizing = EntrySizing.configure(allocation_percent, risk_percent, max_quantity,
                                           0 if cost_per_unit is None else cost_per_unit)
        elif (type(quantity) is not int or quantity <= 0 or
              max_quantity is not None or cost_per_unit is not None):
            raise ValidationError("Supply a positive integer quantity or a dynamic sizing percentage.")
        if mode == "LIVE":
            from .client import BreezeX
            if sizing or not isinstance(client, BreezeX):
                raise ValidationError("Use a BreezeX LIVE client and a fixed quantity.")
            return self._bind_execution(name, LiveExecution(client, quantity, client._mode_generation))
        return self._bind_execution(name, PaperExecution(client, quantity, sizing=sizing))

    def set_fno_execution(self, name, client, *, product, expiry=0, strike=None, steps=1, lots=None,
                          allocation_percent=None, risk_percent=None, max_quantity=None, cost_per_unit=None):
        """Route underlying signals to one long listed future, call or put in PAPER mode."""
        sizing = None
        if allocation_percent is not None or risk_percent is not None:
            if lots is not None:
                raise ValidationError("Choose fixed lots or dynamic sizing.")
            sizing = EntrySizing.configure(allocation_percent, risk_percent, max_quantity,
                                           0 if cost_per_unit is None else cost_per_unit)
        elif max_quantity is not None or cost_per_unit is not None:
            raise ValidationError("Supply dynamic sizing percentages to use sizing limits.")
        elif lots is None:
            lots = 1
        route = Route.configure(product, expiry, strike, steps, lots)
        return self._bind_execution(name, FnoExecution(client, None, sizing=sizing, route=route))

    def set_multileg_execution(self, name, client, *, legs, expiry=0, sequence="BUY_FIRST", require_depth=False):
        """Bind named long and short options to one underlying strategy in PAPER mode."""
        execution = BasketExecution(client, configure_legs(legs, expiry),
                                    sequence=sequence, require_depth=require_depth)
        return self._bind_execution(name, execution)

    def preview_multileg_contracts(self, name, *, spot_price=None):
        """Resolve all legs without orders, retaining pinned contracts while open."""
        with self._lock:
            record = self._registration(name)
            execution = record.execution
            if not isinstance(execution, BasketExecution):
                raise ValidationError("Configure multi-leg execution first.")
            with execution.client._mode_lock, execution.client._stream.ticks.condition:
                positions = execution.resolve(record.definition, spot_price)
                return {p.name: asdict(p) for p in positions}

    def preview_fno_contract(self, name, *, spot_price=None):
        """Return the pinned position or the contract that would be selected for entry."""
        with self._lock:
            record = self._registration(name)
            execution = record.execution
            if not isinstance(execution, FnoExecution):
                raise ValidationError("Configure F&O execution first.")
            return asdict(execution.resolve(record.definition, spot_price))

    def _bind_execution(self, name, execution):
        client = execution.client
        from .client import BreezeX
        live = isinstance(execution, LiveExecution)
        mode = "LIVE" if live else "PAPER"
        if not isinstance(client, BreezeX) or client.get_trading_mode() != mode:
            raise ValidationError(f"Supply a BreezeX client in {mode} mode.")
        with self._lock:
            record = self._registration(name)
            _require_inactive(record)
            if any(self._risk_guards[k].client is not client for k in (None, _key(name)) if k in self._risk_guards):
                raise ValidationError("Use the client bound to the risk limits.")
            if not record.rules:
                raise ValidationError("Configure signal rules first.")
            if isinstance(execution, (FnoExecution, BasketExecution)):
                if record.definition.exchange == "NFO":
                    raise ValidationError("Use an NSE or INDEX underlying for F&O routing.")
            elif record.definition.exchange == "INDEX":
                raise ValidationError("Configure rules for an NSE or NFO instrument first.")
            if record.execution:
                raise ValidationError("Clear the existing automatic execution binding first.")
            if any(r.execution and r.execution.client is client and
                   r.definition.symbol == record.definition.symbol for r in self._strategies.values()):
                raise ValidationError("This instrument is already bound to automatic execution.")
            if _key(name) in self._recovery:
                raise ValidationError("Reconcile restored LIVE orders before binding execution.")
            if not live:
                self._track_paper(client)
            if live:
                if self._recovery:
                    raise ValidationError("Resolve all restored LIVE strategies before arming LIVE execution.")
                execution.check_mode()
                execution = replace(execution, connection=connection_stamp(client))
                if None in self._risk_guards or _key(name) in self._risk_guards:
                    raise ValidationError("Engine risk limits are PAPER-only. Use client LIVE guards.")
                config = replace(record.definition.config, mode="LIVE", confirm_live=True)
                record = replace(record, definition=replace(record.definition, config=config))
            self._record(record.definition, "BINDING", "ARMED")
            self._checks.pop(_key(name), None)
            self._strategies[_key(name)] = replace(record, execution=execution,
                                                   confirmation=record.fresh_confirmation(),
                                                   revision=record.revision + 1)
            self._checkpoint()
            return execution.snapshot()

    def preview_auto_quantity(self, name, *, entry_price, spot_price=None):
        """Return a hypothetical PAPER entry plan without consuming signals or submitting orders."""
        with self._lock:
            record = self._registration(name)
            execution = record.execution
            if not execution or not execution.sizing:
                raise ValidationError("Configure dynamic execution first.")
            definition = record.definition
            if isinstance(execution, FnoExecution):
                definition = execution.resolve(definition, spot_price).instrument(definition)
            return execution.sizing.plan(execution.client, definition, entry_price, execution.protection)

    def get_auto_execution(self, name):
        with self._lock:
            execution = self._registration(name).execution
            return execution.snapshot() if execution else None

    def refresh_live_execution(self, name):
        """Check a pending broker acknowledgement without submitting any order."""
        with self._lock:
            record = self._registration(name)
            if not isinstance(record.execution, LiveExecution):
                raise ValidationError("No LIVE execution binding.")
            return self._refresh_live(_key(name), record)

    def _refresh_live(self, key, record):
        execution, report = record.execution.refresh(record.definition)
        return self._apply_live_update(key, record, execution, report)

    def get_reconciliation_status(self, name):
        with self._lock:
            self._registration(name)
            return deepcopy(self._checks.get(_key(name), (None,))[0])

    def reconcile_strategy(self, name, *, client=None):
        """Check broker state without submitting orders or enabling a restored binding."""
        with self._lock:
            self._check_storage()
            record = self._registration(name)
            key = _key(name)
            recovered = key in self._recovery
            execution = record.execution
            if recovered and client is not None:
                execution = restored_execution(client, self._recovery[key])
                stamp = None
            elif isinstance(execution, LiveExecution) and (client is None or client is execution.client):
                execution.check_mode()
                stamp = connection_stamp(execution.client, poll=True)
            else:
                raise ValidationError("Use the bound LIVE client or supply a client for restored LIVE state.")
            self._reconcile(key, record, execution, recovered, stamp)
            return self.get_reconciliation_status(name)

    def _reconcile(self, key, record, execution, recovered, stamp):
        result, updated, event = compare(execution, record.definition, recovered, stamp)
        self._checks[key] = (result, monotonic() + 2 if result["status"] in ("PENDING", "UNAVAILABLE") else 0)
        self._record(record.definition, "RECONCILIATION", result["status"], mode="LIVE",
                     order_id=result.get("order_id"), broker_quantity=result.get("broker_quantity"),
                     held_quantity=result.get("held_quantity"))
        if recovered or not updated:
            self._checkpoint()
        if not recovered and not updated:
            # Invalidate any signal evaluation that began before this failed check.
            self._strategies[key] = replace(record)
        if updated and not recovered:
            if record.confirmation:
                record = replace(record, confirmation=replace(record.confirmation, candidate=None, count=0))
            return self._apply_live_update(key, record, updated, event)

    def _apply_live_update(self, key, record, execution, report):
        changes = dict(execution=execution)
        if report:
            changes["confirmation"] = record.fresh_confirmation()
            if report["filled_quantity"]:
                when = report["observed_at"]
                changes["protective_exit_at"] = when
                if report["action"] == "ENTRY":
                    changes["reentry"] = record.reentry.entered(when)
                elif not execution.held:
                    changes["reentry"] = record.reentry.exited(when)
        self._strategies[key] = replace(record, **changes)
        event = None
        if report:
            definition = record.definition
            event = dict(name=definition.name, symbol=definition.symbol, timeframe=definition.config.timeframe,
                         signal="HOLD", trigger="ORDER_UPDATE", reason=report["status"], execution=report,
                         is_closed=False, candle_end=None, values={})
            self._record_signal(definition, event)
        elif execution.pending_id and execution.status != record.execution.status:
            self._record(record.definition, "EXECUTION", execution.status, trigger="ORDER_UPDATE",
                         action=execution.action, order_id=execution.pending_id)
        self._checkpoint()
        return event

    def clear_auto_execution(self, name, *, reconciled=False):
        """Disarm without placing orders, cancelling orders or closing positions."""
        with self._lock:
            record = self._registration(name)
            _require_inactive(record)
            if record.execution:
                if isinstance(record.execution, LiveExecution):
                    live = record.execution
                    if (live.pending_id or live.held or live.status == "UNKNOWN") and reconciled is not True:
                        raise ValidationError("Reconcile broker orders and positions before detaching LIVE execution.")
                    config = replace(record.definition.config, mode="PAPER")
                    record = replace(record, definition=replace(record.definition, config=config))
                self._record(self._strategies[_key(name)].definition, "BINDING", "DISARMED")
                self._strategies[_key(name)] = replace(record, execution=None, revision=record.revision + 1)
                self._checkpoint()

    def set_adjustment_rules(self, name, *, rules, reentry_after=(), max_adjustments=1, cooldown_seconds=0):
        """Replace a PAPER basket on directional spot moves. Re-entry requires a fresh BUY."""
        with self._lock:
            basket = self._registration(name).execution
            if not isinstance(basket, BasketExecution):
                raise ValidationError("Bind a PAPER basket before setting adjustments.")
            policy = RollPolicy.for_adjustments(basket, rules, reentry_after, max_adjustments, cooldown_seconds)
            return self._configure_roll(name, policy, adjustments=True)

    def get_adjustment_rules(self, name):
        with self._lock:
            policy = getattr(self._registration(name).execution, "rolling", None)
            return asdict(policy) if policy and policy.adjustments else None

    def clear_adjustment_rules(self, name):
        return self._configure_roll(name, None, adjustments=True)

    def set_auto_roll(self, name, *, strike_move=None, rollover_days=None, rollover_time="14:30",
                      max_rolls=1, cooldown_seconds=0):
        """Enable automatic whole-basket strike moves and/or expiry rolls in PAPER mode."""
        policy = RollPolicy.configure(strike_move, rollover_days, rollover_time, max_rolls, cooldown_seconds)
        return self._configure_roll(name, policy)

    def clear_auto_roll(self, name):
        return self._configure_roll(name, None)

    def _configure_roll(self, name, policy, *, adjustments=False):
        with self._lock:
            record = self._registration(name)
            _require_inactive(record)
            if not isinstance(record.execution, BasketExecution) or record.execution.active:
                raise ValidationError("Bind a flat PAPER basket before configuring automatic rolling.")
            existing = record.execution.rolling
            if existing and bool(existing.adjustments) != adjustments:
                raise ValidationError("Clear the existing roll or adjustment policy before switching.")
            execution = replace(record.execution, rolling=policy)
            self._strategies[_key(name)] = replace(record, execution=execution, revision=record.revision + 1)
            self._checkpoint()
            return asdict(policy) if policy else None

    def get_auto_roll(self, name):
        with self._lock:
            policy = getattr(self._registration(name).execution, "rolling", None)
            return asdict(policy) if policy and not policy.adjustments else None

    def preview_roll(self, name, *, next_expiry=False, direction=None):
        """Preview a due roll or the next listed expiry without placing orders."""
        with self._lock:
            record = self._registration(name)
            basket = record.execution
            if not isinstance(basket, BasketExecution) or not basket.rolling or type(next_expiry) is not bool:
                raise ValidationError("Configure automatic rolling and supply a boolean next_expiry.")
            with basket.client._mode_lock, basket.client._stream.ticks.condition:
                proposal = basket.rolling.proposal(basket, record.definition, calendar._now(),
                                                   preview=next_expiry, direction=direction)
                if not proposal:
                    return None
                reason, candidate, positions, spot = proposal
                return dict(reason=reason, spot=spot, legs={p.name: asdict(p) for p in positions},
                            future=candidate.hedge.contract.symbol if candidate.hedge else None)

    def set_delta_hedging(self, name, *, max_lots, risk_free_rate, iv=None, dividend_yield=0,
                          target_delta=0, delta_band=0, cooldown_seconds=0, expiry=0):
        """Pin an NFO future to a flat PAPER basket and enable whole-lot Delta adjustments."""
        with self._lock:
            record = self._registration(name)
            basket = record.execution
            _require_inactive(record)
            if not isinstance(basket, BasketExecution) or basket.active:
                raise ValidationError("Bind a flat PAPER basket before configuring Delta hedging.")
            if any(leg.name.casefold() == HEDGE for leg in basket.legs):
                raise ValidationError("Reserve the delta_hedge leg name for the future.")
            future = Route.configure("FUT", expiry, None, 1, 1).resolve(basket.client, record.definition)
            hedge = DeltaHedge.configure(future, max_lots, risk_free_rate, dividend_yield, iv,
                                         target_delta, delta_band, cooldown_seconds)
            self._strategies[_key(name)] = replace(record, execution=replace(basket, hedge=hedge),
                                                    revision=record.revision + 1)
            self._checkpoint()
            return hedge.snapshot()

    def get_delta_hedging(self, name):
        with self._lock:
            hedge = getattr(self._registration(name).execution, "hedge", None)
            return hedge.snapshot() if hedge else None

    def clear_delta_hedging(self, name):
        with self._lock:
            record = self._registration(name)
            _require_inactive(record)
            if not isinstance(record.execution, BasketExecution) or record.execution.active:
                raise ValidationError("Stop and flatten the PAPER basket before removing the hedge.")
            self._strategies[_key(name)] = replace(record, execution=replace(record.execution, hedge=None),
                                                    revision=record.revision + 1)
            self._checkpoint()

    def _maintain_basket(self, key, record, stop):
        with self._lock:
            current = self._strategies.get(key)
            if (not current or current.execution is not record.execution or current.status != record.status
                    or current.revision != record.revision or (stop and stop.is_set())):
                return None
            self._check_storage()
            def guard(exposure, legs):
                reason, _ = self._check_risk(key, exposure=exposure, legs=legs)
                if reason:
                    raise ValidationError(reason)
            basket, report = current.execution, None
            trigger, reason = "ROLL", None
            if basket.rolling:
                basket, report, reason = basket.roll(current.definition, current.reentry, guard)
            if not report and basket.hedge:
                trigger, reason = "DELTA_HEDGE", "REBALANCE"
                basket, report = basket.rebalance(current.definition, guard)
            reentry = current.reentry
            event = None
            if report:
                if report["status"] == "FILLED":
                    if trigger == "ROLL":
                        for leg in report["legs"].values():
                            self._entry_owners[leg["order_id"]] = key
                        reentry = reentry.entered(report["filled_at"])
                    else:
                        self._entry_owners[report["order_id"]] = key
                event = dict(name=current.definition.name, symbol=current.definition.symbol,
                             timeframe=current.definition.config.timeframe, signal="HOLD", trigger=trigger,
                             reason=reason, is_closed=False, candle_end=None, values={}, execution=report)
                self._record_signal(current.definition, event)
            if basket != current.execution:
                self._strategies[key] = replace(current, execution=basket, reentry=reentry)
            if report or basket != current.execution:
                self._checkpoint()
            return event

    def set_leg_protection(self, name, leg, *, stoploss=None, target=None, unit="POINTS", exit_scope="BASKET"):
        """Protect one option by premium movement, exiting the basket or only triggered legs."""
        if not isinstance(exit_scope, str) or exit_scope.strip().upper() not in ("BASKET", "LEG"):
            raise ValidationError("Choose BASKET or LEG for exit_scope.")
        policy = PremiumProtection.configure(stoploss, target, unit)
        return self._configure_leg(name, leg, policy, exit_scope.strip().upper())

    def clear_leg_protection(self, name, leg=None):
        """Remove one named rule, or all leg rules when leg is omitted."""
        return self._configure_leg(name, leg, None, None)

    def _configure_leg(self, name, leg, policy, scope):
        with self._lock:
            record = self._registration(name)
            _require_inactive(record)
            basket = record.execution
            if not isinstance(basket, BasketExecution) or basket.active:
                raise ValidationError("Bind a flat PAPER option basket before configuring leg exits.")
            rules = {key: (rule, mode) for key, rule, mode in basket.leg_rules}
            if leg is None and policy is None:
                rules.clear()
            else:
                key = basket.leg_name(leg)
                if policy is None:
                    rules.pop(key, None)
                else:
                    rules[key] = (policy, scope)
            ordered = tuple((item.name, *rules[item.name]) for item in basket.legs if item.name in rules)
            if ordered != basket.leg_rules:
                execution = replace(basket, leg_rules=ordered)
                self._strategies[_key(name)] = replace(record, execution=execution, revision=record.revision + 1)
                self._checkpoint()
            return self.get_leg_protection(name, leg) if policy else None

    def get_leg_protection(self, name, leg=None):
        """Return detached premium thresholds for one leg or all configured legs."""
        with self._lock:
            basket = self._registration(name).execution
            if not isinstance(basket, BasketExecution):
                raise ValidationError("Bind a PAPER option basket first.")
            rules = basket.leg_snapshot()
            return rules if leg is None else rules.get(basket.leg_name(leg))

    def set_combined_premium_protection(self, name, *, stoploss=None, target=None, unit="POINTS"):
        """Configure a full PAPER basket exit on an adverse or favorable net premium move."""
        return self._configure_premium(name, PremiumProtection.configure(stoploss, target, unit))

    def clear_combined_premium_protection(self, name):
        return self._configure_premium(name, None)

    def _configure_premium(self, name, policy):
        with self._lock:
            record = self._registration(name)
            _require_inactive(record)
            basket = record.execution
            if not isinstance(basket, BasketExecution) or basket.active:
                raise ValidationError("Bind a flat PAPER option basket before configuring premium exits.")
            if basket.premium_protection != policy:
                execution = replace(basket, premium_protection=policy)
                self._strategies[_key(name)] = replace(record, execution=execution, revision=record.revision + 1)
                self._checkpoint()
            return policy.snapshot() if policy else None

    def get_combined_premium_protection(self, name):
        """Return a detached snapshot of the configured distances and active premium levels."""
        with self._lock:
            policy = getattr(self._registration(name).execution, "premium_protection", None)
            return policy.snapshot() if policy else None

    def set_auto_protection(self, name, *, stoploss=None, target=None, trail_amount=None, step=None):
        """Configure local exits in points per unit, or gross INR for a PAPER basket."""
        policy = Protection.configure(stoploss, target, trail_amount, step)
        return self._configure_protection(name, policy)

    def clear_auto_protection(self, name):
        return self._configure_protection(name, None)

    def _configure_protection(self, name, policy):
        with self._lock:
            record = self._registration(name)
            _require_inactive(record)
            if not record.execution or record.execution.entry_id or getattr(record.execution, "action", None):
                raise ValidationError("Bind execution and configure protection before entry.")
            if record.execution.protection != policy:
                execution = replace(record.execution, protection=policy)
                self._strategies[_key(name)] = replace(record, execution=execution, revision=record.revision + 1)
                self._checkpoint()
            return self.get_auto_protection(name)

    def get_auto_protection(self, name):
        with self._lock:
            execution = self._registration(name).execution
            return execution.protection.snapshot() if execution and execution.protection else None

    def set_signal_confirmation(self, name, *, observations=2, suppress_duplicates=True):
        """Require consecutive directional observations before dispatching a callback."""
        if type(observations) is not int or observations < 1 or type(suppress_duplicates) is not bool:
            raise ValidationError("Use a positive integer observations and boolean suppress_duplicates.")
        policy = _Confirmation(observations, suppress_duplicates)
        with self._lock:
            record = self._registration(name)
            _require_inactive(record)
            if record.fresh_confirmation() != policy:
                self._strategies[_key(name)] = replace(record, confirmation=policy, revision=record.revision + 1)
                self._checkpoint()
            return self.get_signal_confirmation(name)

    def get_signal_confirmation(self, name):
        """Return the policy and progress as of the last claimed observation."""
        with self._lock:
            state = self._registration(name).confirmation
            return asdict(state) if state else None

    def clear_signal_confirmation(self, name):
        """Restore raw callbacks while retaining tick, candle and schedule claims."""
        with self._lock:
            record = self._registration(name)
            _require_inactive(record)
            if record.confirmation:
                self._strategies[_key(name)] = replace(record, confirmation=None, revision=record.revision + 1)
                self._checkpoint()

    def set_signal_rules(self, name, *, indicators=None, entry=None, exit=None, timeframes=None):
        """Replace the indicator and condition snapshot for an inactive strategy."""
        with self._lock:
            record = self._registration(name)
            _require_inactive(record)
            rules = automation_signals.rules_snapshot(self, indicators, entry, exit,
                                                       record.definition.config.timeframe, timeframes)
            if record.rules != rules:
                if isinstance(record.execution, LiveExecution):
                    raise ValidationError("Disarm LIVE execution before changing signal rules.")
                self._strategies[_key(name)] = replace(
                    record, rules=rules, confirmation=record.fresh_confirmation(), revision=record.revision + 1)
                self._checkpoint()
            return deepcopy(rules)

    def get_signal_rules(self, name):
        with self._lock:
            return deepcopy(self._registration(name).rules)

    def evaluate_signal(self, name, candles, *, at=None):
        """Preview rules on supplied candles without dispatching or requiring a running strategy."""
        with self._lock:
            record = self._registration(name)
        if record.rules is None:
            raise ValidationError("Configure signal rules first.")
        return automation_signals.evaluate(self, record, candles, calendar._local(at))

    def get_live_signal(self, name, client):
        """Read a running strategy's current signal from an existing BreezeX subscription."""
        with self._lock:
            record = self._registration(name)
        return self._closed_signal(record, client)

    def _closed_signal(self, record, client):
        definition = record.definition
        name = definition.name
        config = definition.config
        with self._lock:
            if self._strategies.get(_key(name)) is not record:
                return dict(name=name, symbol=definition.symbol, timeframe=config.timeframe,
                            signal="HOLD", reason="STATE_CHANGED", candle_end=None, values={})
            if record.rules is None or config.trigger != "CANDLE_CLOSE":
                raise ValidationError("Configure signal rules and use CANDLE_CLOSE.")
            market = self.get_market_status(name)
        def hold(reason):
            return dict(name=definition.name, symbol=definition.symbol, timeframe=config.timeframe,
                        signal="HOLD", reason=reason, candle_end=None, values={})
        if not market["eligible"]:
            return hold("INACTIVE" if record.status != "RUNNING" else market["market_state"])
        symbol = definition.symbol
        freshness = client.get_live_freshness([symbol], max_age_seconds=config.max_age_seconds,
                                              max_exchange_age_seconds=config.max_age_seconds)
        if not freshness[symbol]["is_fresh"]:
            return hold("STALE_FEED")
        candles = client.get_live_candles(symbol, config.timeframe, completed_only=True)
        event = automation_signals.evaluate(self, record, candles, calendar._local(None))
        with self._lock:
            if self._strategies.get(_key(name)) is not record:
                return hold("STATE_CHANGED")
            market = self.get_market_status(name)
            if not market["eligible"]:
                return hold(market["market_state"])
            end = event["candle_end"]
            if end is not None and (market["at"].replace(tzinfo=None) - end).total_seconds() > config.max_age_seconds:
                return hold("STALE_CANDLE")
        return event

    def _claim_signal(self, key, record, client, stop):
        """Evaluate outside the registry lock and claim the event only if it is still eligible."""
        definition = record.definition
        config = definition.config
        symbol = definition.symbol
        tick = None
        if config.trigger == "TICK":
            tick = client.get_cached_tick(symbol, max_age_seconds=config.max_age_seconds)
            if not tick or tick.get("last_trade_time") is None:
                return None
            stamp = calendar._local(tick["last_trade_time"])
            price = tick["ltp"]
            if record.last_tick is not None:
                last, prices = record.last_tick
                if stamp < last or (stamp == last and price in prices):
                    return None
            freshness = client.get_live_freshness([symbol], max_age_seconds=config.max_age_seconds,
                                                  max_exchange_age_seconds=config.max_age_seconds)
            if not freshness[symbol]["is_fresh"]:
                return None
            candles = client.get_live_candles(symbol, config.timeframe, completed_only=False)
            if client.get_cached_tick(symbol, max_age_seconds=config.max_age_seconds) != tick:
                return None
            tick = dict(tick, last_trade_time=stamp)
            event = automation_signals.evaluate(self, record, candles, calendar._local(None), tick=tick)
        else:
            # Avoid reevaluating indicators on every poll of the same closed bar.
            if record.last_candle is not None:
                now = calendar._local(None).replace(tzinfo=None)
                next_end = record.last_candle + timedelta(minutes=parse_timeframe(config.timeframe))
                if now.date() == record.last_candle.date() and now < next_end:
                    return None
            event = self._closed_signal(record, client)
        if event["reason"] != "EVALUATED":
            return None
        with self._lock:
            if self._strategies.get(key) is not record or (stop is not None and stop.is_set()):
                return None
            market = self.get_market_status(key)
            if not market["eligible"]:
                return None
            now = market["at"]
            if record.protective_exit_at:
                cutoff = record.protective_exit_at
                if (tick is not None and stamp <= cutoff) or (
                        tick is None and event["candle_end"] <= cutoff.replace(tzinfo=None)):
                    return None
            changes = {}
            if record.schedule is not None:
                slot = now.replace(second=0, microsecond=0)
                if ((record.last_slot is not None and slot <= record.last_slot)
                        or not record.schedule.due(slot, market["opens_at"])):
                    return None
                changes["last_slot"] = slot
            if tick is not None:
                if (not 0 <= (now - stamp).total_seconds() <= config.max_age_seconds
                        or now.replace(tzinfo=None) >= event["candle_end"]):
                    return None
                seen = record.last_tick[1] if record.last_tick and record.last_tick[0] == stamp else frozenset()
                changes["last_tick"] = (stamp, seen | {price})
            else:
                end = event["candle_end"]
                if end.date() != now.date() or (record.last_candle is not None and end <= record.last_candle):
                    return None
                changes["last_candle"] = end
            emit = True
            if record.confirmation:
                gap = (tick is None and record.schedule is None and record.last_candle is not None
                       and event["candle_end"] - record.last_candle >
                       timedelta(minutes=parse_timeframe(config.timeframe)))
                state, emit = record.confirmation.observe(event["signal"], now.date(), gap)
                changes["confirmation"] = state
                event.update(confirmed=emit, confirmation_count=state.count)
            event.update(trigger=config.trigger, is_closed=tick is None)
            if emit and record.execution:
                def guard(exposure, legs):
                    reason, _ = self._check_risk(key, exposure=exposure, legs=legs)
                    if reason:
                        raise ValidationError(reason)

                self._check_storage()
                if isinstance(record.execution, LiveExecution):
                    execution, result = record.execution.execute(definition, event, record.reentry,
                                                                 before_live=self._before_live)
                    self._write_pending = None
                else:
                    execution, result = record.execution.execute(definition, event, record.reentry, guard)
                changes["execution"] = execution
                event["execution"] = result
                if result["status"] == "FILLED":
                    if result["action"] == "ENTRY":
                        for leg in result.get("legs", {"single": result}).values():
                            self._entry_owners[leg["order_id"]] = key
                    transition = record.reentry.entered if result["action"] == "ENTRY" else record.reentry.exited
                    changes["reentry"] = transition(result["filled_at"])
                if record.confirmation and result["status"] != "FILLED":
                    # A blocked order must not prevent a later distinct observation from retrying.
                    previous = record.confirmation
                    last = previous.last_emitted if previous.session == now.date() else None
                    changes["confirmation"] = replace(state, last_emitted=last)
            # Claim pending and suppressed observations too. A repeated poll cannot advance a streak.
            self._strategies[key] = replace(record, **changes)
            self._record_signal(definition, event, emit)
            self._checkpoint()
            if not emit:
                return None
            return event
