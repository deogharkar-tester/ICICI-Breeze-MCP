"""Local stop-distance risk sizing. No orders, balance reads or margin assumptions."""
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from numbers import Integral

from . import trading_calendar as calendar
from .exceptions import InvalidInstrumentMasterError, ValidationError
from .instrument_frame import _frame
from .orders import _price
from .symbol_mapper import normalize


def _number(value, field, *, zero=False):
    try:
        n = Decimal(str(value))
        if (n.is_finite() and (n > 0 or (zero and not n))
                and -12 <= n.adjusted() <= 17 and "_" not in str(value)):
            return Fraction(n)
    except InvalidOperation:
        pass
    raise ValidationError(f"Invalid {field} for risk sizing.")


def _risk_lots(budget, risk, distance, units):
    """Round a fractional risk budget down to complete lots."""
    return (budget * risk / 100) // (distance * units)


def _listed_lot(client, tradingsymbol, entry_price, stop_loss=None, require_lot=False, *, exchange=None):
    name = normalize(tradingsymbol)
    if not client.get_instrument_status()["fresh"]:
        raise InvalidInstrumentMasterError("Refresh the instrument master before sizing a listed symbol.")
    frame = _frame(client._instrument_dir)
    rows = frame[(frame.trading_symbol == name) & ((frame.exchange == "NFO") |
                                                  ((frame.exchange == "NSE") & (frame.series == "EQ")))]
    if len(rows) != 1:
        raise ValidationError("Supply a unique NSE EQ or dated NFO trading symbol.")
    row = rows.iloc[0]
    if exchange is not None and row.exchange != exchange:
        raise ValidationError("Instrument does not match the strategy exchange.")
    if row.exchange == "NFO":
        expiry = row.expiry.date()
        now = calendar._now()
        index = expiry if row.instrument_name.endswith("IDX") else None
        if expiry < now.date() or (expiry == now.date() and
                now.time() >= calendar.session_close(expiry, "NFO", index)):
            raise ValidationError("Contract has expired.")
    elif require_lot:
        raise ValidationError("Use calculate_quantity for NSE equities.")
    tick = Decimal(str(row.tick_size))
    if not tick.is_finite() or tick <= 0:
        raise InvalidInstrumentMasterError("Invalid tick size.")
    _price(entry_price, tick, "entry_price")
    if stop_loss is not None:
        _price(stop_loss, tick, "stop_loss")
    return int(row.lot_size)


def _size(client, capital, risk_percent, entry_price, stop_loss, lot_size,
          tradingsymbol, transaction_type, cost_per_unit, *, require_lot):
    budget = _number(capital, "capital")
    risk = _number(risk_percent, "risk_percent")
    if risk > 100:
        raise ValidationError("risk_percent must be greater than zero and at most 100.")
    entry = _number(entry_price, "entry_price")
    stop = _number(stop_loss, "stop_loss")
    extra = _number(cost_per_unit, "cost_per_unit", zero=True)
    if entry == stop:
        raise ValidationError("Entry and stop must differ.")
    side = "BUY" if stop < entry else "SELL"
    if transaction_type is not None and (not isinstance(transaction_type, str)
                                         or transaction_type.strip().upper() != side):
        raise ValidationError("Use a stop below a BUY entry or above a SELL entry.")

    if tradingsymbol is not None:
        if lot_size is not None:
            raise ValidationError("Supply either tradingsymbol or lot_size.")
        lot_size = _listed_lot(client, tradingsymbol, entry_price, stop_loss, require_lot)
    elif lot_size is None and not require_lot:
        lot_size = 1
    if isinstance(lot_size, bool) or not isinstance(lot_size, Integral) or lot_size <= 0:
        raise ValidationError("Supply a positive integer lot_size or a listed NFO tradingsymbol.")
    units = int(lot_size)
    # Rational arithmetic preserves exact boundaries even with fractional tick sizes.
    lots = _risk_lots(budget, risk, abs(entry - stop) + extra, units)
    return lots, units


class SizingMixin:
    def calculate_quantity(self, capital, risk_percent, entry_price, stop_loss, *, lot_size=None,
                           tradingsymbol=None, transaction_type=None, cost_per_unit=0):
        """Whole units within the planned risk budget, rounded down to complete lots."""
        lots, units = _size(self, capital, risk_percent, entry_price, stop_loss, lot_size,
                            tradingsymbol, transaction_type, cost_per_unit, require_lot=False)
        return lots * units

    def calculate_lots(self, capital, risk_percent, entry_price, stop_loss, *, lot_size=None,
                       tradingsymbol=None, transaction_type=None, cost_per_unit=0):
        """Whole lots within the planned risk budget. Zero means even one lot exceeds it."""
        lots, _ = _size(self, capital, risk_percent, entry_price, stop_loss, lot_size,
                        tradingsymbol, transaction_type, cost_per_unit, require_lot=True)
        return lots
