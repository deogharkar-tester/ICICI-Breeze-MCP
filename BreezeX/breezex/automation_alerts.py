"""Opt-in, process-local delivery of new strategy journal events."""
from collections import deque
from copy import deepcopy
from inspect import iscoroutinefunction
from threading import Condition, Thread, current_thread, TIMEOUT_MAX
from uuid import uuid4

from .exceptions import ValidationError


_TRIGGERS = {"ROLL", "DELTA_HEDGE", "CANDLE_CLOSE", "TICK", "RISK", "PROTECTION", "ORDER_UPDATE"}
_EVENTS = {"LIFECYCLE", "BINDING", "SIGNAL", "EXECUTION", "RECONCILIATION", "ERROR"}


def _choices(values, allowed=None):
    if values is None:
        return None
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, (list, tuple, set, frozenset)) or not values or any(
            not isinstance(v, str) or not v.strip() for v in values):
        raise ValidationError("Supply a nonempty string or collection of strings.")
    normalized = {v.strip().upper() for v in values}
    if allowed and not normalized <= allowed:
        raise ValidationError("Choose from " + ", ".join(sorted(allowed)) + ".")
    return normalized


class _Subscription:
    def __init__(self, callback, filters, capacity):
        self.callback = callback
        self.filters = filters
        self.queue = deque(maxlen=capacity)
        self.condition = Condition()
        self.worker = None
        self.busy = False
        self.stats = dict(matched=0, delivered=0, dropped=0, callback_errors=0)

    def push(self, row):
        if any(options and row.get(key, "").upper() not in options for key, options in self.filters.items()):
            return
        with self.condition:
            self.stats["matched"] += 1
            if len(self.queue) == self.queue.maxlen:
                self.stats["dropped"] += 1
            # Journal rows are immutable internally. Copy on the worker before delivery.
            self.queue.append(row)
            if self.worker is None:
                self.worker = Thread(target=self.run, name="BreezeX-alerts", daemon=True)
                try:
                    self.worker.start()
                except RuntimeError:
                    self.worker = None
                    self.stats["dropped"] += len(self.queue)
                    self.queue.clear()
            self.condition.notify_all()

    def run(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.queue or self.callback is None, timeout=30)
                if not self.queue:
                    self.worker = None
                    return
                callback, row = self.callback, self.queue.popleft()
                self.busy = True
            try:
                callback(deepcopy(row))
            except Exception:
                outcome = "callback_errors"
            else:
                outcome = "delivered"
            with self.condition:
                self.stats[outcome] += 1
                self.busy = False
                self.condition.notify_all()

    def snapshot(self):
        with self.condition:
            return dict(self.stats, queued=len(self.queue), in_flight=self.busy,
                        capacity=self.queue.maxlen, active=self.callback is not None)

    def close(self):
        with self.condition:
            self.callback = None
            self.stats["dropped"] += len(self.queue)
            self.queue.clear()
            self.condition.notify_all()
            return self.snapshot()


class AlertMixin:
    def subscribe_strategy_alerts(self, callback, *, name=None, events=None, statuses=None,
                                  mode=None, triggers=None, queue_size=256):
        """Return a subscription ID. Each handler receives matching new events in journal order."""
        if not callable(callback) or iscoroutinefunction(callback) or iscoroutinefunction(
                getattr(callback, "__call__", None)):
            raise ValidationError("Supply a synchronous alert callback.")
        if type(queue_size) is not int or not 1 <= queue_size <= 10000:
            raise ValidationError("Use a queue_size from 1 to 10000.")
        filters = dict(name=_choices(name), event=_choices(events, _EVENTS), status=_choices(statuses),
                       mode=_choices(mode, {"PAPER", "LIVE"}), trigger=_choices(triggers, _TRIGGERS))
        token = uuid4().hex
        with self._lock:
            self._alerts[token] = _Subscription(callback, filters, queue_size)
        return token

    def _alert_subscription(self, token):
        with self._lock:
            if not isinstance(token, str) or token not in self._alerts:
                raise ValidationError("Unknown strategy alert subscription.")
            return self._alerts[token]

    def get_strategy_alert_status(self, token):
        """Return delivery counters without exposing the handler or payloads."""
        return self._alert_subscription(token).snapshot()

    def flush_strategy_alerts(self, token, *, timeout=5):
        """Wait for an idle queue outside the engine lock. Return False on timeout."""
        if type(timeout) not in (int, float) or not 0 <= timeout <= TIMEOUT_MAX:
            raise ValidationError("Use a finite nonnegative timeout in seconds.")
        sub = self._alert_subscription(token)
        with sub.condition:
            if current_thread() is sub.worker:
                raise ValidationError("A callback cannot wait for its own queue.")
            return sub.condition.wait_for(lambda: not sub.queue and not sub.busy, timeout=timeout)

    def unsubscribe_strategy_alerts(self, token):
        """Discard queued events. An already claimed callback may finish."""
        with self._lock:
            sub = self._alert_subscription(token)
            del self._alerts[token]
            return sub.close()
