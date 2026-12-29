"""Read-only account and order book access."""
from collections import defaultdict
from collections.abc import Mapping
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext

from .contracts import MONTHS, master_date
from . import api, holdings
from .instrument_frame import _frame
from .symbol_mapper import normalize
from .exceptions import InvalidContractError, InvalidDateRangeError, InvalidResponseError, ValidationError


def _exchange(value):
    if not isinstance(value, str) or value.upper() not in ("NSE", "NFO"):
        raise InvalidContractError("Use NSE or NFO.")
    return value.upper()


def _fund_amount(client, mode, paper_funds, field, blocked=None):
    if not isinstance(mode, str) or mode.upper() not in ("LIVE", "PAPER"):
        raise ValidationError("Use PAPER or LIVE.")
    if mode.upper() == "PAPER":
        data = paper_funds
        error = ValidationError
    else:
        if paper_funds is not None:
            raise ValidationError("Use mode='PAPER' for simulated funds.")
        data = client.get_funds()
        error = InvalidResponseError
    return _cash_amount(data, error, field, blocked)


def _cash_amount(data, error, field, blocked=None, *, extra=None):
    if not isinstance(data, Mapping):
        raise error("Expected a monetary snapshot for the selected mode.")

    def amount(key):
        value = data.get(key)
        if isinstance(value, (str, int, float, Decimal)) and not isinstance(value, bool):
            try:
                number = Decimal(str(value))
                if number.is_finite() and number.copy_abs() < 10**18:
                    return number
            except InvalidOperation:
                pass
        raise error(f"Missing or invalid monetary field: {key}.")

    with localcontext() as context:
        context.prec = 40
        result = amount(field)
        if extra:
            addition = amount(extra)
            if result < 0 or addition < 0:
                raise error("Negative margin requirement.")
            result += addition
        if blocked:
            used = amount(blocked)
            if used < 0 or result < 0:
                raise error("Expected nonnegative allocation and blocked funds.")
            result = max(Decimal(0), result - used)
        return float(result.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _margin_leg(order):
    expiry = order.expiry
    return dict(
        stock_code=order.stock_code, product=order.product_type.lower(),
        action=order.transaction_type.lower(), quantity=str(order.quantity),
        price=format(order.price, "f"),
        expiry_date=f"{expiry.day:02d}-{MONTHS[expiry.month - 1].title()}-{expiry.year}",
        right={None: "others", "CE": "call", "PE": "put"}[order.right],
        strike_price=format(order.strike, "f").removesuffix(".0") if order.strike else "0",
        cover_order_flow="N", fresh_order_type="N", cover_limit_rate="0",
        cover_sltp_price="0", fresh_limit_rate="0", open_quantity="0",
    )


def _margin_mode(mode, paper_margin):
    if not isinstance(mode, str) or mode.upper() not in ("LIVE", "PAPER"):
        raise ValidationError("Use PAPER or LIVE.")
    if mode.upper() == "LIVE" and paper_margin is not None:
        raise ValidationError("Use mode='PAPER' for simulated margin.")
    return mode.upper()


def _table(data):
    import pandas as pd
    try:
        return pd.DataFrame(data)
    except (TypeError, ValueError, KeyError, OverflowError):
        raise InvalidResponseError("Malformed account records.") from None


def _paper_positions(book, *, include_flat=False):
    net = defaultdict(int)
    for record in book.orders.values():
        if record["status"] == "FILLED":
            order = record["order"]
            net[order.tradingsymbol, order.exchange] += (
                order.quantity if order.transaction_type == "BUY" else -order.quantity)
    return {key: units for key, units in net.items() if units or include_flat}


def _contract(rows, row, exchange):
    """Match an exact listed exchange contract, never an automatic expiry."""
    code = str(row.get("stock_code", "")).strip().upper()
    product = str(row.get("product_type", "")).upper()
    matches = rows[(rows.stock_code == code) & (rows.exchange == exchange)]
    if exchange == "NSE" and product == "CASH":
        matches = matches[matches.series == "EQ"]
    elif exchange == "NFO" and product in ("FUTURES", "OPTIONS"):
        raw = str(row.get("expiry_date", "")).split("T")[0]
        try:
            day = date.fromisoformat(raw) if raw[:4].isdigit() else master_date(raw)
            matches = matches[matches.expiry.dt.date == day]
            if product == "FUTURES":
                matches = matches[matches.instrument_type == "FUTURE"]
            else:
                side = {"CALL": "CE", "PUT": "PE", "CE": "CE", "PE": "PE"}[str(row.get("right")).upper()]
                strike = Decimal(str(row.get("strike_price")))
                matches = matches[(matches.option_type == side) &
                                  matches.strike_price.map(lambda x: Decimal(str(x)) == strike)]
        except (InvalidOperation, KeyError, ValueError, OverflowError):
            raise InvalidResponseError("Invalid position contract.") from None
    else:
        raise ValidationError("Unsupported position product.")
    if len(matches) != 1:
        raise ValidationError("Cannot identify a unique listed position.")
    return matches.iloc[0].trading_symbol


def _live_positions(client, state, exchange, *, include_flat=False, with_cost=False):
    data = api.call(state, api.positions)["data"]
    if not isinstance(data, list) or any(not isinstance(r, dict) for r in data):
        raise InvalidResponseError("Expected a portfolio position list.")
    positions = {}
    frame = None
    for row in data:
        segment = _exchange(row.get("exchange_code"))
        if exchange and segment != exchange:
            continue
        try:
            quantity = Decimal(str(row.get("quantity")))
            if not quantity.is_finite() or abs(quantity) >= 10**18 or quantity != quantity.to_integral_value():
                raise InvalidOperation
        except InvalidOperation:
            raise InvalidResponseError("Invalid position quantity.") from None
        if not quantity and not include_flat:
            continue
        action = str(row.get("action")).upper()
        if quantity and (action not in ("BUY", "SELL") or (quantity < 0 and action != "SELL")):
            raise InvalidResponseError("Cannot verify position direction.")
        if frame is None:
            frame = _frame(client._instrument_dir)
        key = _contract(frame, row, segment), segment
        if key in positions:
            raise ValidationError("Ambiguous position rows for the same instrument.")
        units = int(abs(quantity)) * (1 if action == "BUY" else -1)
        positions[key] = (units, row.get("average_price")) if with_cost else units
    return positions


class PortfolioMixin:
    def get_positions(self, *, mode=None, exchange=None):
        """Raw broker rows by default. Pass PAPER or LIVE for signed positions including flat rows."""
        if mode is None:
            if exchange is not None:
                raise ValidationError("Specify PAPER or LIVE when filtering positions by exchange.")
            return _table(self._call(api.positions)["data"])
        return self._position_snapshot(mode, exchange, include_flat=True)

    def get_open_positions(self, *, mode=None, exchange=None):
        """Return nonzero positions in the selected mode (default: current trading mode)."""
        return self._position_snapshot(mode, exchange, include_flat=False)

    def get_net_quantity(self, tradingsymbol, *, exchange=None, mode=None):
        """Signed units for one exact trading symbol, or zero when absent."""
        name = normalize(tradingsymbol)
        positions = self.get_open_positions(exchange=exchange, mode=mode)
        matches = positions.loc[positions["tradingsymbol"] == name, "net_quantity"]
        if len(matches) > 1:
            raise ValidationError("Specify the exchange for this trading symbol.")
        return int(matches.iloc[0]) if len(matches) else 0

    def _position_snapshot(self, mode, exchange, *, include_flat):
        import pandas as pd
        segment = _exchange(exchange) if exchange is not None else None
        with self._mode_lock:
            source = self._trading_mode if mode is None else mode
            if not isinstance(source, str) or source.upper() not in ("PAPER", "LIVE"):
                raise ValidationError("Use PAPER or LIVE.")
            source = source.upper()
            state = self._session
            if source == "PAPER":
                router = self._stream.ticks
                with router.condition:
                    net = _paper_positions(router.paper, include_flat=include_flat)
        if source == "LIVE":
            net = _live_positions(self, state, segment, include_flat=include_flat)
        rows = [(symbol, ex, units, "LONG" if units > 0 else "SHORT" if units < 0 else "FLAT", source)
                for (symbol, ex), units in net.items() if segment is None or ex == segment]
        return pd.DataFrame.from_records(rows, columns=(
            "tradingsymbol", "exchange", "net_quantity", "side", "trading_mode"))

    def get_holdings(self, tradingsymbol=None, *, mode=None):
        """Raw demat rows by default. A symbol or explicit mode selects normalized NSE holdings."""
        if mode is None and tradingsymbol is None:
            return _table(self._call(api.holdings)["data"])
        return holdings.snapshot(self, "LIVE" if mode is None else mode, tradingsymbol)

    def get_holding_value(self, tradingsymbol=None, *, mode="LIVE", prices=None):
        """Indicative INR market value. Defaults to broker demat. PAPER requires supplied prices."""
        return holdings.holding_value(self, tradingsymbol, mode, prices)

    def get_funds(self):
        return self._call(api.funds)["data"]

    def get_balance(self, *, mode="LIVE", paper_funds=None):
        """Total bank balance in INR. PAPER reads only the supplied snapshot."""
        return _fund_amount(self, mode, paper_funds, "total_bank_balance")

    def get_available_funds(self, exchange=None, *, mode="LIVE", paper_funds=None):
        """Unallocated INR, or estimated unblocked allocation for NSE or NFO."""
        if exchange is None:
            return _fund_amount(self, mode, paper_funds, "unallocated_balance")
        segment = {"NSE": "equity", "NFO": "fno"}[_exchange(exchange)]
        return _fund_amount(self, mode, paper_funds, f"allocated_{segment}",
                            f"block_by_trade_{segment}")

    def get_margins(self, exchange="NFO"):
        return self._call(api.margins, _exchange(exchange))["data"]

    def get_available_margin(self, exchange="NFO", *, mode="LIVE", paper_margin=None):
        """Estimated unblocked cash allocation in INR, excluding collateral and credit."""
        segment = _exchange(exchange)
        if _margin_mode(mode, paper_margin) == "PAPER":
            data, error = paper_margin, ValidationError
        else:
            data, error = self.get_margins(segment), InvalidResponseError
        return _cash_amount(data, error, "amount_allocated", "block_by_trade")

    def get_margin_required(self, tradingsymbol, *, exchange, transaction_type, quantity,
                            price, product_type=None, mode="LIVE", paper_margin=None):
        """Single limit order estimate in INR. Never submits or reserves an order."""
        source = _margin_mode(mode, paper_margin)
        order = self.validate_order(tradingsymbol, exchange=exchange, transaction_type=transaction_type,
                                    quantity=quantity, price=price, product_type=product_type,
                                    order_type="LIMIT")
        if order.exchange == "NSE":
            if order.transaction_type != "BUY" or paper_margin is not None:
                raise ValidationError("NSE supports delivery buys only, without a margin snapshot.")
            return _cash_amount({"cost": order.price * order.quantity}, ValidationError, "cost")
        if source == "PAPER":
            if paper_margin is None and order.product_type == "OPTIONS" and order.transaction_type == "BUY":
                return _cash_amount({"premium": order.price * order.quantity}, ValidationError, "premium")
            data, error = paper_margin, ValidationError
        else:
            data = self._call(api.query, "margincalculator", exchange_code="NFO",
                              list_of_positions=[_margin_leg(order)])["data"]
            error = InvalidResponseError
        return _cash_amount(data, error, "span_margin_required", extra="non_span_margin_required")

    def get_orderbook(self, exchange="NSE", start=None, end=None):
        import pandas as pd
        try:
            end = pd.Timestamp.now(tz="Asia/Kolkata") if end is None else pd.Timestamp(end)
            start = end.normalize() if start is None else pd.Timestamp(start)
            if pd.isna(start) or pd.isna(end):
                raise ValueError
        except (TypeError, ValueError, AttributeError, OverflowError):
            raise InvalidDateRangeError("Use order timestamps with timezone offsets.") from None
        return _table(self._call(api.orders, _exchange(exchange), start, end)["data"])
