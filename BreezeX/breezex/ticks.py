"""Quote and depth Socket.IO event routing. Per-subscription last values, no REST calls."""
from collections import deque
from datetime import datetime
from math import isfinite
from threading import Condition, Thread
from time import monotonic

from .live_candles import CandleBook
from .placement import PaperBook
from .exceptions import NetworkError, ValidationError
from .symbol_mapper import normalize
from .trading_calendar import IST, _now


def _parse(packet, symbol):
    if len(packet) not in (21, 23):
        return None
    raw = packet[2]
    try:
        price = float(raw)
    except (ValueError, TypeError, OverflowError):
        return None
    if isinstance(raw, bool) or not isfinite(price) or price <= 0:
        return None
    traded = broker_time(packet[-2])
    return dict(trading_symbol=symbol, token=packet[0], ltp=price,
                last_trade_time=traded, received_at=_now())


def broker_time(stamp):
    traded = None
    try:
        seconds = float(stamp)
        if not isinstance(stamp, bool) and seconds > 0:
            traded = datetime.fromtimestamp(seconds, IST)
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    return traded


class TickRouter:
    def __init__(self, feed="quote", parser=_parse):
        self.paper = PaperBook() if feed == "quote" else None
        self.feed = feed
        self.parser = parser
        # Never take the socket lifecycle lock from a transport callback.
        self.condition = Condition()
        self.socket = None
        self.routes = {}
        self.started = {}
        self.tokens = {}
        self.latest = {}
        self.candles = {}
        self.watches = {}
        self.indicator_worker = None
        self.callback = None
        self.pending = deque(maxlen=1024)
        self.worker = None
        self.waiters = {}
        self.stats = dict(received=0, invalid=0, callback_errors=0, dropped_callbacks=0)

    def attach(self, socket):
        with self.condition:
            self.socket = socket

    def detach(self, socket):
        with self.condition:
            if socket is self.socket:
                self.socket = None
                self.candles.clear()
                self.routes.clear()
                self.started.clear()
                self.tokens.clear()
                self.latest.clear()
                self.pending.clear()
                self.condition.notify_all()

    def add(self, token, name, session=None):
        with self.condition:
            if self.socket is not None:
                if session is not None and token not in self.candles:
                    self.candles[token] = CandleBook(*session)
                if token not in self.routes:
                    self.started[token] = monotonic()
                self.routes.setdefault(token, {})[name] = None
                self.tokens[name] = token

    def clear_watches(self):
        with self.condition:
            self.watches.clear()
            self.condition.notify_all()

    def remove(self, token):
        with self.condition:
            for handle, watch in list(self.watches.items()):
                if self.tokens.get(watch.symbol) == token:
                    del self.watches[handle]
            for name in self.routes.pop(token, {}):
                self.tokens.pop(name, None)
            self.started.pop(token, None)
            self.latest.pop(token, None)
            self.candles.pop(token, None)
            self.condition.notify_all()

    @staticmethod
    def _copy(event):
        result = event.copy()
        if "levels" in result:
            result["levels"] = [level.copy() for level in event["levels"]]
        return result

    def cached(self, names, max_age_seconds, *, prices=False):
        if max_age_seconds is not None and (type(max_age_seconds) not in (int, float)
                                            or not 0 <= max_age_seconds < float("inf")):
            raise ValidationError("Use a finite, nonnegative cache age or None.")
        try:
            labels = {name: normalize(name) for name in names}
        except TypeError:
            raise ValidationError("Supply a symbol or iterable of symbols.") from None
        result = {}
        with self.condition:
            if self.socket is None or not self.socket.connected:
                self.latest.clear()
                return dict.fromkeys(labels)
            now = monotonic()
            for name, label in labels.items():
                entry = self.latest.get(self.tokens.get(label))
                if entry is None or (max_age_seconds is not None and now - entry[0] > max_age_seconds):
                    result[name] = None
                else:
                    result[name] = entry[1]["ltp"] if prices else self._copy(entry[1])
        return result

    def freshness(self, names, limit, exchange_limit, state):
        if isinstance(names, str):
            names = [names]
        try:
            labels = None if names is None else {name: normalize(name) for name in names}
        except TypeError:
            raise ValidationError("Supply a symbol or iterable of symbols.") from None
        with self.condition:
            if labels is None:
                labels = {name: name for name in self.tokens}
            if state == "connected" and (self.socket is None or not self.socket.connected):
                state = "dropped"
            now, checked = monotonic(), _now()
            result = {}
            for key, label in labels.items():
                token = self.tokens.get(label) if state == "connected" else None
                entry = self.latest.get(token)
                age = exchange_age = received = stamp = waiting = None
                if state != "connected":
                    status = state
                elif token is None:
                    status = "unsubscribed"
                elif entry is None:
                    waiting = now - self.started[token]
                    status = "waiting" if waiting <= limit else "overdue"
                else:
                    arrival, event = entry
                    age = now - arrival
                    received = event["received_at"]
                    stamp = event.get("last_trade_time" if self.feed == "quote" else "exchange_time")
                    exchange_age = (checked - stamp).total_seconds() if stamp else None
                    status = "fresh" if age <= limit else "stale"
                    if status == "fresh" and exchange_limit is not None:
                        if exchange_age is None:
                            status = "missing_timestamp"
                        elif exchange_age < 0:
                            status = "future_timestamp"
                        elif exchange_age > exchange_limit:
                            status = "stale_exchange"
                result[key] = dict(status=status, is_fresh=status == "fresh", feed=self.feed,
                                   token=token, checked_at=checked, received_at=received,
                                   age_seconds=age, exchange_time=stamp, exchange_age_seconds=exchange_age,
                                   waiting_seconds=waiting)
            return result

    def clear_cache(self):
        with self.condition:
            count = len(self.latest)
            now = monotonic()
            for token in self.latest:
                self.started[token] = now
            self.latest.clear()
            return count

    def set_callback(self, callback):
        if callback is not None and not callable(callback):
            raise ValidationError("Use a callable or None.")
        with self.condition:
            self.callback = callback
            self.pending.clear()
            self.condition.notify_all()

    def receive(self, socket, packet):
        if not isinstance(packet, (list, tuple)) or not packet or not isinstance(packet[0], str):
            return
        token = packet[0]
        with self.condition:
            route = self.routes.get(token)
            if socket is not self.socket or not route:
                return
            tick = self.parser(packet, next(iter(route)))
            if tick is None:
                self.stats["invalid"] += 1
                return
            # Store the unexposed event before notifying consumers, even if the
            # callback queue is full. Consumers receive independent copies.
            self.latest[token] = (monotonic(), tick)
            self.stats["received"] += 1
            if self.paper is not None:
                self.paper.observe(route, tick)
            if token in self.candles:
                self.candles[token].observe(tick, packet)
            for routes, output in self.waiters.values():
                if routes.get(token) is route and not output:
                    output.append(self._copy(tick))
            if self.callback is not None:
                if len(self.pending) == self.pending.maxlen:
                    self.stats["dropped_callbacks"] += 1
                self.pending.append((route, tick))
                if self.worker is None:
                    self.worker = Thread(target=self._dispatch, daemon=True, name=f"BreezeX-{self.feed}")
                    self.worker.start()
            self.condition.notify_all()

    def _dispatch(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.pending or self.socket is None or self.callback is None)
                if not self.pending:
                    self.worker = None
                    return
                route, tick = self.pending.popleft()
                if self.routes.get(tick["token"]) is not route:
                    continue
                callback = self.callback
            try:
                callback(self._copy(tick))
            except Exception:
                with self.condition:
                    self.stats["callback_errors"] += 1

    def wait(self, name, timeout):
        if type(timeout) not in (float, int) or not 0 <= timeout <= 86400:
            raise ValidationError("Use a timeout from 0 to 86400 seconds.")
        name = normalize(name) if name is not None else None
        with self.condition:
            if self.socket is None:
                raise NetworkError("Connect the market socket first.")
            routes = {k: v for k, v in self.routes.items() if name is None or name in v}
            if not routes:
                raise ValidationError(f"Subscribe the requested symbol to the {self.feed} feed first.")
            output = []
            waiter = object()
            self.waiters[waiter] = (routes, output)
            try:
                def ready():
                    return output or not any(self.routes.get(k) is v for k, v in routes.items())
                if not self.condition.wait_for(ready, timeout):
                    return None
                if not output:
                    raise NetworkError("Subscription ended while waiting.")
                return output[0]
            finally:
                del self.waiters[waiter]
