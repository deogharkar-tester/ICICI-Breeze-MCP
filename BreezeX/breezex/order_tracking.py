"""Read-only order snapshots and bounded polling for paper and broker IDs."""
from decimal import Decimal, InvalidOperation
from time import monotonic, sleep

from . import api
from .exceptions import InvalidResponseError, ValidationError
from .trading_calendar import _now

_STATUS = {
    "REQUESTED": "REQUESTED", "QUEUED": "QUEUED", "ORDERED": "OPEN", "OPEN": "OPEN",
    "TRIGGER PENDING": "TRIGGER_PENDING", "FREEZED": "FROZEN", "FROZEN": "FROZEN",
    "PARTIALLY EXECUTED": "PARTIALLY_FILLED", "EXECUTED": "FILLED", "FILLED": "FILLED",
    "REJECTED": "REJECTED", "EXPIRED": "EXPIRED", "CANCELLED": "CANCELLED",
    "CANCELED": "CANCELLED",
    "PARTIALLY EXECUTED AND CANCELLED": "PARTIALLY_FILLED_CANCELLED",
    "PARTIALLY EXECUTED AND EXPIRED": "PARTIALLY_FILLED_EXPIRED",
}
_TERMINAL = {"FILLED", "REJECTED", "CANCELLED", "EXPIRED",
             "PARTIALLY_FILLED_CANCELLED", "PARTIALLY_FILLED_EXPIRED"}


def _snapshot(key, exchange, mode, status, raw, quantity, filled, pending, cancelled):
    return dict(order_id=key, exchange=exchange, trading_mode=mode, status=status,
                raw_status=raw, is_terminal=status in _TERMINAL, quantity=quantity,
                filled_quantity=filled, pending_quantity=pending, cancelled_quantity=cancelled,
                checked_at=_now())


def _units(value):
    if value is None or value == "":
        return None
    try:
        number = Decimal(str(value))
        if number.is_finite() and 0 <= number < 10**18 and number == number.to_integral_value():
            return int(number)
    except InvalidOperation:
        pass
    raise InvalidResponseError("Invalid order quantity in Breeze response.")


def _broker_snapshot(rows, key, exchange):
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise InvalidResponseError("Expected one matching Breeze order.")
    row = rows[0]
    raw = row.get("status")
    if (str(row.get("order_id", "")).replace(" ", "") != key
            or row.get("exchange_code") != exchange or not isinstance(raw, str) or not raw.strip()):
        raise InvalidResponseError("Order identity or status could not be verified.")
    status = _STATUS.get(" ".join(raw.upper().split()), "UNKNOWN")
    total, pending, cancelled, filled = (_units(row.get(field)) for field in
        ("quantity", "pending_quantity", "cancelled_quantity", "executed_quantity"))
    if total is not None:
        if not total or sum(x for x in (pending, cancelled, filled) if x is not None) > total:
            raise InvalidResponseError("Inconsistent order quantities.")
        if status == "FILLED":
            if pending or cancelled or filled not in (None, total):
                raise InvalidResponseError("Inconsistent filled order.")
            filled = total
        elif status in ("PARTIALLY_FILLED", "PARTIALLY_FILLED_CANCELLED"):
            if filled is None and pending is not None and cancelled is not None:
                filled = total - pending - cancelled
        elif status in ("OPEN", "QUEUED", "REQUESTED", "TRIGGER_PENDING") and pending == total:
            filled = 0
        if status.startswith("PARTIALLY_") and filled is not None and not 0 < filled < total:
            raise InvalidResponseError("Inconsistent partial execution.")
    return _snapshot(key, exchange, "LIVE", status, raw, total, filled, pending, cancelled)


class OrderTrackingMixin:
    def get_order_details(self, order_id, *, exchange=None):
        """Read a new snapshot. Explicit exchange enables a broker lookup for an untracked ID."""
        return self._order_snapshot(order_id, exchange, self._session)

    def _order_snapshot(self, order_id, exchange, state):
        if not isinstance(order_id, str) or not order_id.strip():
            raise ValidationError("Supply an order ID.")
        if exchange is not None:
            if not isinstance(exchange, str) or exchange.strip().upper() not in ("NSE", "NFO"):
                raise ValidationError("Use NSE or NFO.")
            exchange = exchange.strip().upper()
        if order_id.upper().startswith("PAPER-"):
            record = self.get_paper_order(order_id)
            order, status = record["order"], record["status"]
            if exchange and exchange != order.exchange:
                raise ValidationError("Exchange differs from the paper order.")
            units = order.quantity
            waiting = status == "OPEN" and order.trigger_price is not None and not record["triggered"]
            normalized = "TRIGGER_PENDING" if waiting else status
            return _snapshot(order_id, order.exchange, "PAPER", normalized, status, units,
                             units if status == "FILLED" else 0, units if status == "OPEN" else 0,
                             units if status == "CANCELLED" else 0)

        key = order_id.replace(" ", "")
        if not key.isascii() or not key.isalnum():
            raise ValidationError("Invalid broker order ID.")
        with state.lock:
            if self._session is not state:
                raise ValidationError("Session changed during order tracking.")
            known = state.order_exchanges.get(key)
            if known and exchange and known != exchange:
                raise ValidationError("Exchange differs from the submitted order.")
            segment = known or exchange
            if not segment:
                raise ValidationError("Supply exchange for an order outside this session.")
            rows = api.call(state, api.query, "order", exchange_code=segment, order_id=key)["data"]
            if self._session is not state:
                raise ValidationError("Session changed during order tracking.")
            return _broker_snapshot(rows, key, segment)

    def get_order_status(self, order_id, *, exchange=None):
        """Return the normalized status string for a paper or live order."""
        return self.get_order_details(order_id, exchange=exchange)["status"]

    def wait_for_order(self, order_id, *, exchange=None, timeout=30, poll_interval=1):
        """Return the terminal snapshot or None. Zero timeout checks once."""
        if type(timeout) not in (int, float) or not 0 <= timeout <= 86400:
            raise ValidationError("Use a timeout from 0 to 86400 seconds.")
        if type(poll_interval) not in (int, float) or not 0 < poll_interval <= 86400:
            raise ValidationError("Use a positive polling interval up to 86400 seconds.")
        state = self._session
        deadline = monotonic() + timeout
        while True:
            snapshot = self._order_snapshot(order_id, exchange, state)
            if snapshot["is_terminal"]:
                return snapshot
            remaining = deadline - monotonic()
            if remaining <= 0:
                return None
            sleep(min(poll_interval, remaining))
            if monotonic() >= deadline:
                return None
