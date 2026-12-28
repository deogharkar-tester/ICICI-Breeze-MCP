"""Paper fills and read-only Breeze trade list and trade detail queries."""
from decimal import Decimal, InvalidOperation, localcontext

from . import api, trading_calendar as calendar
from .exceptions import InvalidDateRangeError, InvalidResponseError, ValidationError
from .order_tracking import _units
from .portfolio import _exchange

_COLUMNS = ("order_id", "exchange_code", "stock_code", "action", "quantity", "execution_price",
            "average_cost", "trade_date", "exchange_trade_time", "trade_id", "exchange_trade_id",
            "product_type", "order_type", "expiry_date", "right", "strike_price", "brokerage_amount",
            "taxes", "total_transaction_cost", "trading_mode")


def _price(value):
    try:
        amount = Decimal(str(value))
        if amount.is_finite() and 0 < amount < 10**18:
            return amount
    except InvalidOperation:
        pass
    raise InvalidResponseError("Invalid trade price.")


def _rows(rows, exchange, key=None):
    if not isinstance(rows, list):
        raise InvalidResponseError("Expected a trade list.")
    result, seen = [], set()
    for row in rows:
        if not isinstance(row, dict) or row.get("exchange_code") != exchange:
            raise InvalidResponseError("Invalid trade or exchange mismatch.")
        raw = row.get("order_id", key)
        oid = raw.replace(" ", "") if isinstance(raw, str) else ""
        if not oid.isascii() or not oid.isalnum() or (key and oid != key):
            raise InvalidResponseError("Inconsistent trade order ID.")
        quantity = _units(row.get("executed_quantity" if key else "quantity"))
        if not quantity:
            raise InvalidResponseError("Missing or zero trade quantity.")
        item = {field: row.get(field) for field in _COLUMNS}
        action = str(row.get("action", "")).upper()
        item.update(order_id=oid, trading_mode="LIVE", quantity=quantity,
                    action={"B": "BUY", "S": "SELL"}.get(action, action),
                    taxes=row.get("taxes", row.get("total_taxes")))
        if key:
            trade_id = row.get("exchange_trade_id") or row.get("trade_id")
            if trade_id and str(trade_id) in seen:
                raise InvalidResponseError("Duplicate execution ID.")
            if trade_id:
                seen.add(str(trade_id))
            item["execution_price"] = _price(row.get("execution_price"))
        else:
            item["average_cost"] = _price(row.get("average_cost"))
        result.append(item)
    return result


def _paper_row(record):
    order, when = record["order"], record["filled_at"]
    return dict(order_id=record["order_id"], exchange_code=order.exchange, stock_code=order.stock_code,
                quantity=order.quantity, action=order.transaction_type, trading_mode="PAPER",
                product_type=order.product_type, order_type=order.order_type, expiry_date=order.expiry,
                right=order.right, strike_price=order.strike, trade_date=when.date(),
                exchange_trade_time=when, execution_price=record["fill_price"],
                average_cost=record["fill_price"])


def _window(start, end):
    import pandas as pd
    try:
        stop = pd.Timestamp(calendar._now() if end is None else end)
        begin = stop.tz_convert(calendar.IST).normalize() if start is None else pd.Timestamp(start)
        if pd.isna(begin) or pd.isna(stop) or begin.tzinfo is None or stop.tzinfo is None or begin > stop:
            raise ValueError
        return begin, stop
    except (TypeError, ValueError, OverflowError):
        raise InvalidDateRangeError("Use ordered trade timestamps with timezone offsets.") from None


class TradeMixin:
    def _order_fills(self, order_id, exchange):
        if not isinstance(order_id, str) or not order_id.strip():
            raise ValidationError("Supply an order ID.")
        segment = _exchange(exchange) if exchange is not None else None
        if order_id.startswith("PAPER-"):
            record = self.get_paper_order(order_id)
            if segment and segment != record["order"].exchange:
                raise ValidationError("Exchange differs from the paper order.")
            return [_paper_row(record)] if record["status"] == "FILLED" else []
        key = order_id.replace(" ", "")
        if not key.isascii() or not key.isalnum():
            raise ValidationError("Invalid broker order ID.")
        state = self._session
        with state.lock:
            known = state.order_exchanges.get(key)
            if known and segment and known != segment:
                raise ValidationError("Exchange differs from the submitted order.")
            segment = known or segment
            if not segment:
                raise ValidationError("Supply exchange for an order outside this session.")
            return self._read_trades(state, segment, key)

    def _read_trades(self, state, segment, key=None, **window):
        if self._session is not state:
            raise ValidationError("Session changed during trade lookup.")
        if key:
            window["order_id"] = key
        rows = api.call(state, api.query, "trades", exchange_code=segment, **window)["data"]
        if self._session is not state:
            raise ValidationError("Session changed during trade lookup.")
        return _rows(rows, segment, key)

    def get_execution_price(self, order_id, *, exchange=None):
        """Quantity-weighted Decimal price of reported fills, or None for no fills."""
        fills = self._order_fills(order_id, exchange)
        if not fills:
            return None
        with localcontext() as context:
            context.prec = 38
            value = sum(row["quantity"] * row["execution_price"] for row in fills)
            return value / sum(row["quantity"] for row in fills)

    def get_tradebook(self, exchange=None, start=None, end=None, *, order_id=None, mode=None):
        """Return a new DataFrame of trades for a time window or one order."""
        import pandas as pd
        if order_id is not None:
            if any(value is not None for value in (start, end, mode)):
                raise ValidationError("Order-specific lookups accept only order_id and exchange.")
            rows = self._order_fills(order_id, exchange)
        else:
            source = self.get_trading_mode() if mode is None else mode
            if not isinstance(source, str) or source.upper() not in ("PAPER", "LIVE"):
                raise ValidationError("Use PAPER or LIVE.")
            segment = _exchange(exchange) if exchange is not None else None
            begin, stop = _window(start, end)
            if source.upper() == "LIVE":
                rows = self._read_trades(self._session, segment or "NSE", **api.window(begin, stop))
            else:
                router = self._stream.ticks
                with router.condition:
                    rows = [_paper_row(r) for r in router.paper.orders.values()
                            if r["status"] == "FILLED" and begin <= r["filled_at"] <= stop
                            and (not segment or r["order"].exchange == segment)]
        return pd.DataFrame.from_records(rows, columns=_COLUMNS)
