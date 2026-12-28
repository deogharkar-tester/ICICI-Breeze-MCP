"""Client-local duplicate protection. Callers hold the client's mode lock."""
from time import monotonic

from .exceptions import DuplicateOrderError, OrderOutcomeUnknown, ValidationError

_WINDOW = 5.0


def _identity(order):
    return (order.trading_mode, order.exchange, order.tradingsymbol, order.transaction_type)


def _signature(order):
    return (*_identity(order), order.product_type, order.order_type, order.quantity,
            order.price, order.trigger_price, order.validity)


class OrderSafety:
    def __init__(self):
        self.recent = {}
        self.keys = {}
        self.uncertain = set()

    def check(self, order, key=None):
        """Return an acknowledged replay ID, or None to allow one new submission."""
        signature = _signature(order)
        if key is not None:
            if (not isinstance(key, str) or not 1 <= len(key) <= 128
                    or not key.isprintable() or key.strip() != key):
                raise ValidationError("Use a printable idempotency_key of 1–128 characters without outer spaces.")
            previous = self.keys.get((order.trading_mode, key))
            if previous is not None:
                original, oid = previous
                if original != signature:
                    raise ValidationError("This idempotency_key already identifies a different order.")
                if oid is not None:
                    return oid
        if _identity(order) in self.uncertain:
            raise OrderOutcomeUnknown("Earlier submission unresolved for this instrument and side. Reconcile with the broker.")
        now = monotonic()
        for item in tuple(self.recent):
            if now - self.recent[item][0] >= _WINDOW:
                del self.recent[item]
        if key is None and signature in self.recent:
            raise DuplicateOrderError(self.recent[signature][1])
        return None

    def record(self, order, oid, key=None):
        signature = _signature(order)
        if key is not None:
            self.keys[order.trading_mode, key] = (signature, oid)
        if oid is None:
            self.uncertain.add(_identity(order))
        else:
            self.recent[signature] = (monotonic(), oid)
