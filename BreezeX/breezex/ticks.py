"""Quote-only Socket.IO event routing. No REST calls or last-value cache."""
from collections import deque
from datetime import datetime
from math import isfinite
from threading import Condition, Thread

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
    traded = None
    stamp = packet[-2]
    try:
        seconds = float(stamp)
        if not isinstance(stamp, bool) and seconds > 0:
            traded = datetime.fromtimestamp(seconds, IST)
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    return dict(trading_symbol=symbol, token=packet[0], ltp=price,
                last_trade_time=traded, received_at=_now())


class TickRouter:
    def __init__(self):
        # Never take the socket lifecycle lock from a transport callback.
        self.condition = Condition()
        self.socket = None
        self.routes = {}
        self.callback = None
        self.pending = deque(maxlen=1024)
        self.worker = None
        self.waiters = {}
        self.stats = dict(received=0, invalid=0, callback_errors=0, dropped_callbacks=0)

    def attach(self, socket):
        with self.condition:
            self.socket = socket
        socket.on("stock", lambda data=None, *args: self.receive(socket, data))
        socket.on("disconnect", lambda *args: self.detach(socket))

    def detach(self, socket):
        with self.condition:
            if socket is self.socket:
                self.socket = None
                self.routes.clear()
                self.pending.clear()
                self.condition.notify_all()

    def add(self, token, name):
        with self.condition:
            if self.socket is not None:
                self.routes.setdefault(token, {})[name] = None

    def remove(self, token):
        with self.condition:
            self.routes.pop(token, None)
            self.condition.notify_all()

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
            tick = _parse(packet, next(iter(route)))
            if tick is None:
                self.stats["invalid"] += 1
                return
            self.stats["received"] += 1
            for routes, output in self.waiters.values():
                if routes.get(token) is route and not output:
                    output.append(tick.copy())
            if self.callback is not None:
                if len(self.pending) == self.pending.maxlen:
                    self.stats["dropped_callbacks"] += 1
                self.pending.append((route, tick))
                if self.worker is None:
                    self.worker = Thread(target=self._dispatch, daemon=True, name="BreezeX-ticks")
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
                callback(tick)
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
                raise ValidationError("Subscribe the requested symbol to the quote feed first.")
            output = []
            waiter = object()
            self.waiters[waiter] = (routes, output)
            try:
                def ready():
                    return output or not any(self.routes.get(k) is v for k, v in routes.items())
                if not self.condition.wait_for(ready, timeout):
                    return None
                if not output:
                    raise NetworkError("Quote subscription ended while waiting.")
                return output[0]
            finally:
                del self.waiters[waiter]
