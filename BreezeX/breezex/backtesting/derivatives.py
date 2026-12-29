"""One historical NFO contract per replay, supplied by the caller."""
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal

from ..charges import _amount
from ..exceptions import ValidationError
from ..trading_calendar import cache_day
from .capital import PositionSizing, _units
from .execution import _choice


@dataclass(frozen=True)
class Contract:
    symbol: str
    instrument: str
    expiry: date
    lot_size: int
    strike: Decimal | None
    direction: str
    margin_per_lot: Decimal | None
    is_index: bool

    def sizing(self, plan):
        if plan is None:
            return PositionSizing(units=self.lot_size, lot_size=self.lot_size)
        if plan.lot_size != self.lot_size:
            raise ValidationError("Sizing lot_size must match the contract.")
        if plan.margin_percent != 100 and (self.instrument != "FUT" or self.margin_per_lot):
            raise ValidationError("Percentage margin applies only to futures without fixed margin.")
        return plan


class DerivativeData:
    def prepare_derivative_data(self, data, timeframe=1, *, symbol, instrument, expiry,
                                lot_size, strike=None, direction="LONG", margin_per_lot=None,
                                is_index=False, warmup_bars=0, strict=True):
        """Bind contract terms to futures prices or option premiums for one expiry."""
        if not isinstance(symbol, str) or not symbol.strip() or type(is_index) is not bool:
            raise ValidationError("Supply a symbol and boolean is_index.")
        instrument = _choice(instrument, ("FUT", "CE", "PE"))
        direction = _choice(direction, ("LONG", "SHORT"))
        if isinstance(expiry, str):
            try:
                expiry = date.fromisoformat(expiry)
            except ValueError:
                raise ValidationError("Use YYYY-MM-DD for expiry.") from None
        if not isinstance(expiry, date) or isinstance(expiry, datetime) or not cache_day(expiry):
            raise ValidationError("Expiry must be a trading date.")
        if instrument == "FUT":
            if strike is not None:
                raise ValidationError("Omit strike for futures.")
        else:
            strike = _amount(strike, "strike", positive=True)
            if direction == "SHORT" and margin_per_lot is None:
                raise ValidationError("Supply margin_per_lot for short options.")
        if margin_per_lot is not None:
            margin_per_lot = _amount(margin_per_lot, "margin_per_lot", positive=True)
        contract = Contract(symbol.strip().upper(), instrument, expiry, _units(lot_size, "lot_size"),
                            strike, direction, margin_per_lot, is_index)
        return self._prepare(data, timeframe, "NFO", expiry if is_index else None,
                             warmup_bars, strict, contract)

    def get_backtest_contract(self):
        with self._lock:
            return asdict(self._contract) if self._contract else None
