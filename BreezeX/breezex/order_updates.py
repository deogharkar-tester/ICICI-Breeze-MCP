"""Account notifications and local paper events, independent of market subscriptions."""
from collections import deque
from threading import Condition, RLock, Thread

from .exceptions import InvalidResponseError, ValidationError
from .order_tracking import _TERMINAL, _units
from .stream import MarketStream
from .trading_calendar import _now

ORDER_URL = "https://livefeeds.icicidirect.com"
_CODES = {"R": "REQUESTED", "Q": "QUEUED", "O": "OPEN", "P": "PARTIALLY_FILLED",
          "E": "FILLED", "J": "REJECTED", "X": "EXPIRED", "B": "PARTIALLY_FILLED_EXPIRED",
          "D": "PARTIALLY_FILLED_CANCELLED", "F": "FROZEN", "C": "CANCELLED"}


def _decode(data):
    # Only copy selected order fields. The envelope also carries private account data.
    if not isinstance(data, (list, tuple)) or len(data) < 47:
        raise ValueError
    kind = str(data[11])
    if kind in ("4", "5"):
        action, status, reference, total, filled, cancelled, expired = 15, 20, 23, 24, 26, 27, 28
    elif kind in ("6", "7"):
        action, status, reference, total, filled, cancelled, expired = 21, 25, 26, 27, 28, 29, 30
    else:
        raise ValueError
    key = str(data[reference]).replace(" ", "")
    if type(data[reference]) not in (str, int) or not key.isascii() or not key.isalnum():
        raise ValueError
    raw = str(data[status]).strip().upper()
    if len(raw) != 1:
        raise ValueError
    label = _CODES.get(raw, "UNKNOWN")
    qty, done, removed, lapsed = (_units(data[i]) for i in (total, filled, cancelled, expired))
    if not qty or sum(n or 0 for n in (done, removed, lapsed)) > qty:
        raise ValueError
    if label in _TERMINAL:
        pending = 0
    elif kind in ("4", "5"):
        pending = _units(data[25])
    else:
        pending = None if None in (done, removed, lapsed) else qty - done - removed - lapsed
    if pending is not None and pending > qty:
        raise ValueError
    side = {"B": "BUY", "S": "SELL"}.get(str(data[action]).upper(), "UNKNOWN")
    return dict(order_id=key, exchange=str(data[13]).strip().upper(), stock_code=str(data[14]).strip(),
                transaction_type=side, trading_mode="LIVE", event="UPDATE", status=label,
                raw_status=raw, is_terminal=label in _TERMINAL, quantity=qty, filled_quantity=done,
                cancelled_quantity=removed, pending_quantity=pending, received_at=_now())


class OrderUpdates:
    url = ORDER_URL

    def __init__(self):
        self.lifecycle = RLock()
        self.lock = Condition()
        self.stream = MarketStream(notifications=self)
        self.callback = self.mode = self.worker = None
        self.queue = deque(maxlen=1024)
        self.stats = dict(received=0, invalid=0, dropped=0, callback_errors=0, delivered=0)

    def live(self, socket, data=None, *args):
        with self.lock:
            if self.mode != "LIVE" or self.stream.socket is not socket or self.stream.lost.is_set():
                return
            try:
                event = _decode(data)
            except (InvalidResponseError, ValueError, TypeError, OverflowError):
                self.stats["invalid"] += 1
                return
            self._enqueue(event)

    def paper(self, record, event):
        with self.lock:
            if self.mode != "PAPER":
                return
            order, status = record["order"], record["status"]
            if status == "OPEN" and order.trigger_price is not None and not record["triggered"]:
                status = "TRIGGER_PENDING"
            qty = order.quantity
            self._enqueue(dict(order_id=record["order_id"], trading_mode="PAPER", event=event,
                               exchange=order.exchange, stock_code=order.stock_code,
                               transaction_type=order.transaction_type, status=status,
                               raw_status=record["status"], is_terminal=status in _TERMINAL,
                               quantity=qty, filled_quantity=qty if status == "FILLED" else 0,
                               pending_quantity=qty if record["status"] == "OPEN" else 0,
                               cancelled_quantity=qty if status == "CANCELLED" else 0,
                               received_at=_now()))

    def _enqueue(self, event):
        self.stats["received"] += 1
        if len(self.queue) == self.queue.maxlen:
            self.stats["dropped"] += 1
        self.queue.append(event)
        if self.worker is None:
            self.worker = Thread(target=self._dispatch, daemon=True, name="BreezeX-orders")
            try:
                self.worker.start()
            except RuntimeError:
                self.worker = None
                self.stats["dropped"] += len(self.queue)
                self.queue.clear()
        self.lock.notify()

    def _dispatch(self):
        while True:
            with self.lock:
                self.lock.wait_for(lambda: self.queue or self.callback is None, timeout=30)
                if not self.queue:
                    self.worker = None
                    return
                callback, event = self.callback, self.queue.popleft()
            try:
                callback(event)
            except Exception:
                with self.lock:
                    self.stats["callback_errors"] += 1
            else:
                with self.lock:
                    self.stats["delivered"] += 1

    def stop(self):
        with self.lifecycle:
            with self.lock:
                self.mode = self.callback = None
                self.queue.clear()
                self.lock.notify_all()
            self.stream.close()


class OrderUpdatesMixin:
    def subscribe_order_updates(self, callback, *, mode=None, timeout=10, auto_reconnect=True):
        """Subscribe one callback to PAPER or the account-wide LIVE notification socket."""
        if not callable(callback) or type(auto_reconnect) is not bool:
            raise ValidationError("Supply a callable and boolean auto_reconnect.")
        if type(timeout) not in (float, int) or not 0 < timeout <= 120:
            raise ValidationError("Use a socket timeout above 0 and up to 120 seconds.")
        mode = self.get_trading_mode() if mode is None else mode
        if not isinstance(mode, str) or mode.strip().upper() not in ("PAPER", "LIVE"):
            raise ValidationError("Use PAPER or LIVE.")
        mode = mode.strip().upper()
        updates = self._order_updates
        with updates.lifecycle:
            updates.stop()
            with updates.lock:
                updates.callback, updates.mode = callback, mode
            if mode == "LIVE":
                try:
                    updates.stream.connect(self, timeout, auto_reconnect, 5, 1)
                except BaseException:
                    updates.stop()
                    raise
            return self.get_order_update_status()

    def unsubscribe_order_updates(self):
        """Drop queued events and stop notifications. An active callback may finish."""
        self._order_updates.stop()

    def get_order_update_status(self):
        """Return source, local subscription state and cumulative callback counters."""
        updates = self._order_updates
        with updates.lifecycle:
            status = updates.stream.status()["status"] if updates.mode == "LIVE" else (
                "subscribed" if updates.mode == "PAPER" else "disconnected")
            with updates.lock:
                return dict(mode=updates.mode, status=status, queued=len(updates.queue), **updates.stats)
