"""Personal order writes. Never send a write through the read retry loop."""
from collections import deque
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from http.client import HTTPSConnection
import json
from datetime import UTC, datetime
from threading import Lock
from time import monotonic, sleep
from uuid import uuid4

from .contracts import master_date
from .cost_basis import journal_fill
from .exceptions import (AuthenticationError, OrderOutcomeUnknown,
                         RateLimitError, ValidationError, rejection)

_writes = deque()
_lock = Lock()


def wait_for_write_capacity():
    """Pace a batch before reading the next order. _reserve still enforces the limit."""
    with _lock:
        delay = _writes[0] + 1 - monotonic() if len(_writes) >= 10 else 0
    if delay > 0:
        sleep(delay)


def _reserve():
    with _lock:
        now = monotonic()
        while _writes and _writes[0] <= now - 1:
            _writes.popleft()
        if len(_writes) >= 10:
            raise RateLimitError("Local order request limit reached.")
        _writes.append(now)


def _payload(order):
    data = dict(stock_code=order.stock_code, exchange_code=order.exchange,
                product=order.product_type.lower(), action=order.transaction_type.lower(),
                quantity=str(order.quantity), price=format(order.price, "f"),
                validity=order.validity.lower(), order_type=order.order_type.lower())
    if order.trigger_price is not None:
        data["stoploss"] = format(order.trigger_price, "f")
    if order.expiry:
        data.update(expiry_date=order.expiry.isoformat() + "T06:00:00.000Z",
                    right={None: "others", "CE": "call", "PE": "put"}[order.right],
                    strike_price=format(order.strike, "f").removesuffix(".0") if order.strike else "0")
    return data


def _unknown():
    return OrderOutcomeUnknown("Order outcome unknown. Check the broker order book before resubmitting.")


def _result(status, result):
    if not isinstance(result, dict) or status >= 500 or status == 408:
        raise _unknown()
    codes = {str(status), str(result.get("Status"))}
    success = result.get("Success")
    if codes == {"200"} and isinstance(success, dict) and not result.get("Error"):
        value = success.get("order_id")
        if isinstance(value, str):
            value = value.replace(" ", "")
        if isinstance(value, str) and value.isascii() and value.isalnum():
            return value
    # A malformed or server-side failure must not be treated as a definite rejection.
    if (success is None and result.get("Error") and
            all(code == "200" or (len(code) == 3 and code.isdigit() and code.startswith("4")
                                  and code != "408") for code in codes)
            and codes != {"200"}):
        raise rejection("order", codes, result["Error"])
    raise _unknown()


def verify_open(rows, key, order, *, cancelling=False):
    """Only cancellation can act on the unfilled portion of a partial execution."""
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise ValidationError("Cannot verify a unique live order.")
    row = rows[0]
    expected = dict(exchange_code=order.exchange, stock_code=order.stock_code,
                    product_type=order.product_type, action=order.transaction_type,
                    order_type=order.order_type, validity=order.validity)
    status = str(row.get("status", "")).upper()
    allowed = {"ORDERED", "OPEN", "TRIGGER PENDING"}
    if cancelling:
        allowed.update({"REQUESTED", "QUEUED", "PARTIALLY EXECUTED"})
    if (str(row.get("order_id", "")).replace(" ", "") != key
            or status not in allowed
            or any(str(row.get(k, "")).upper() != v for k, v in expected.items())):
        raise ValidationError("Live order is not open or differs from the local order.")
    pending = order.quantity
    if status == "PARTIALLY EXECUTED":
        try:
            pending = Decimal(str(row.get("pending_quantity")))
            if not (pending.is_finite() and 0 < pending < order.quantity and pending == pending.to_integral_value()):
                raise InvalidOperation
        except InvalidOperation:
            raise ValidationError("Cannot verify the remaining order quantity.") from None
    numbers = dict(quantity=order.quantity, pending_quantity=pending,
                   cancelled_quantity=0, price=order.price, stoploss=order.trigger_price or 0)
    if order.expiry:
        raw = str(row.get("expiry_date", "")).split("T")[0]
        try:
            expiry = datetime.fromisoformat(raw).date() if raw[:4].isdigit() else master_date(raw)
        except (ValueError, OverflowError):
            raise ValidationError("Cannot verify derivative expiry.") from None
        right = {None: "others", "CE": "call", "PE": "put"}[order.right]
        if expiry != order.expiry or str(row.get("right")).lower() != right:
            raise ValidationError("Derivative contract differs from the original order.")
        numbers["strike_price"] = order.strike or 0
    try:
        if all(Decimal(str(row.get(k))) == v for k, v in numbers.items()):
            return
    except InvalidOperation:
        pass
    raise ValidationError("Order quantities or prices changed. Reconcile with the broker.")


def submit(state, order, *, order_id=None):
    """Caller holds the session and mode locks and has reserved REST capacity."""
    data = _payload(order)
    if order_id is not None:
        for field in ("stock_code", "product", "action"):
            del data[field]
        data["order_id"] = order_id
        data.setdefault("stoploss", "0")
    return _write(state, "PUT" if order_id is not None else "POST", data)


def cancel(state, order_id, exchange):
    return _write(state, "DELETE", dict(order_id=order_id, exchange_code=exchange))


def squareoff(state, order):
    data = _payload(order)
    data["product_type"] = data.pop("product")
    return _write(state, "POST", data, endpoint="squareoff")


def _write(state, method, data, *, endpoint="order"):
    key, secret, _ = state.values
    body = json.dumps(data, separators=(",", ":"))
    _reserve()
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    digest = sha256((stamp + body + secret).encode()).hexdigest()
    headers = {"Content-Type": "application/json", "X-AppKey": key,
               "X-SessionToken": state.token, "X-Timestamp": stamp, "X-Checksum": "token " + digest}
    conn = HTTPSConnection("api.icicidirect.com", timeout=state.policy.timeout)
    try:
        try:
            conn.request(method, "/breezeapi/api/v1/" + endpoint, body, headers)
            response = conn.getresponse()
            status = response.status
            result = json.loads(response.read())
        finally:
            conn.close()
    except Exception:
        raise _unknown() from None
    try:
        return _result(status, result)
    except AuthenticationError:
        state.token = None
        raise


class PaperBook:
    """Access under the quote router condition. Only pending orders receive ticks."""
    def __init__(self):
        self.notify = None
        self.orders = {}
        self.pending = {}
        self.realized = {}
        self.journal = []
        self.fill_day = None
        self.day_start = {}
        self.carried = False
        self.open_costs = {}  # (symbol, exchange) -> (signed units, average fill price)

    def place(self, order, price):
        key = "PAPER-" + uuid4().hex
        record = self.orders[key] = dict(order_id=key, order=order, status="OPEN",
                                         fill_price=None, filled_at=None, triggered=False)
        self._apply(record, price)
        if self.notify:
            self.notify(record, "PLACED")
        return key

    def close(self, key, status):
        record = self.orders[key]
        name = record["order"].tradingsymbol
        self.pending[name].remove(key)
        if not self.pending[name]:
            del self.pending[name]
        record["status"] = status
        if self.notify:
            self.notify(record, status)

    def modify(self, key, order, price):
        record = self.orders[key]
        record["order"] = order
        self._apply(record, price)
        if self.notify:
            self.notify(record, "MODIFIED")
        return key

    def _apply(self, record, price):
        key, order = record["order_id"], record["order"]
        if price is not None:
            self._match(record, price, order.checked_at)
        if record["status"] == "OPEN":
            if order.validity == "IOC":
                record["status"] = "CANCELLED"
            else:
                self.pending.setdefault(order.tradingsymbol, set()).add(key)
        if record["status"] != "OPEN" and order.tradingsymbol in self.pending:
            keys = self.pending[order.tradingsymbol]
            keys.discard(key)
            if not keys:
                del self.pending[order.tradingsymbol]

    def _match(self, record, price, when):
        order = record["order"]
        buy = order.transaction_type == "BUY"
        trigger = order.trigger_price
        if trigger is not None and not record["triggered"]:
            record["triggered"] = price >= trigger if buy else price <= trigger
            if not record["triggered"]:
                return
        if (buy and price <= order.price) or (not buy and price >= order.price):
            # Apply fills in execution order, including delayed and modified orders.
            key = order.tradingsymbol, order.exchange
            delta = order.quantity if buy else -order.quantity
            if self.fill_day != when.date():
                self.fill_day = when.date()
                self.day_start = self.realized.copy()
                self.carried = bool(self.open_costs)
            self.journal.append(journal_fill(self.open_costs, self.realized, key, delta, price,
                                             when, record["order_id"], record["order_id"]))
            record.update(status="FILLED", fill_price=price, filled_at=when)

    @staticmethod
    def fresh_price(tick, now):
        if tick and tick["last_trade_time"] and 0 <= (now - tick["last_trade_time"]).total_seconds() <= 5:
            return Decimal(str(tick["ltp"]))

    def observe(self, aliases, tick):
        if not self.pending:
            return
        price = self.fresh_price(tick, tick["received_at"])
        for name in aliases:
            keys = self.pending.get(name)
            if not keys:
                continue
            for key in tuple(keys):
                record = self.orders[key]
                order = record["order"]
                triggered = record["triggered"]
                if tick["received_at"].date() != order.checked_at.date():
                    record["status"] = "EXPIRED"
                elif price is not None and tick["last_trade_time"] >= order.checked_at.replace(microsecond=0):
                    self._match(record, price, tick["received_at"])
                if record["status"] != "OPEN":
                    keys.remove(key)
                    if self.notify:
                        self.notify(record, record["status"])
                elif self.notify and triggered != record["triggered"]:
                    self.notify(record, "TRIGGERED")
            if not keys:
                del self.pending[name]
