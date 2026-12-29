"""Size a PAPER entry against its named capital reservation and initial stop."""
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from .capital import _paise
from .exceptions import ValidationError
from .sizing import _listed_lot, _number, _risk_lots


def _percent(value, field):
    if _number(value, field) > 100:
        raise ValidationError(f"Use {field} above zero and at most 100.")
    return Decimal(str(value))


@dataclass(frozen=True, slots=True)
class EntrySizing:
    allocation_percent: Decimal
    risk_percent: Decimal | None
    max_quantity: int | None
    cost_per_unit: Decimal

    @classmethod
    def configure(cls, allocation_percent, risk_percent, max_quantity, cost_per_unit):
        if max_quantity is not None and (type(max_quantity) is not int or max_quantity <= 0):
            raise ValidationError("Use a positive integer max_quantity.")
        allocation = _percent(100 if allocation_percent is None else allocation_percent, "allocation_percent")
        risk = None if risk_percent is None else _percent(risk_percent, "risk_percent")
        return cls(allocation, risk, max_quantity, Decimal(_paise(cost_per_unit)) / 100)

    def plan(self, client, definition, price, protection):
        if client.get_trading_mode() != "PAPER":
            raise ValidationError("Dynamic sizing requires PAPER mode.")
        _, entries = client._capital_snapshot("PAPER")
        reserved = entries.get(definition.name.casefold(), 0)
        if not reserved:
            raise ValidationError("Reserve PAPER capital under the strategy name before entry.")
        # Work in whole paise and round down even at fractional allocation boundaries.
        paise = (reserved * Fraction(self.allocation_percent)) // 100
        budget = Fraction(paise, 100)
        entry = _number(price, "entry_price")
        lot = _listed_lot(client, definition.symbol, price, exchange=definition.exchange or "NSE")
        if lot <= 0:
            raise ValidationError("Invalid listed lot size.")
        cost = Fraction(self.cost_per_unit)
        lots = budget // ((entry + cost) * lot)
        if self.max_quantity is not None:
            lots = min(lots, self.max_quantity // lot)
        distance = None
        if protection:
            distances = [d for d in (protection.stoploss, protection.trail_amount) if d is not None]
            if distances and max(distances) >= entry:
                raise ValidationError("Stop distances must be below the entry price.")
            distance = min(distances, default=None)
        if self.risk_percent is not None:
            if distance is None:
                raise ValidationError("Risk sizing requires stoploss or trail_amount protection.")
            risk_lots = _risk_lots(budget, Fraction(self.risk_percent), Fraction(distance) + cost, lot)
            lots = min(lots, risk_lots)
        units = lots * lot
        return dict(reserved_capital=Decimal(reserved) / 100, allocated_capital=Decimal(paise) / 100,
                    entry_price=Decimal(str(price)), lot_size=lot, lots=lots, quantity=units,
                    planned_cost=units * (Decimal(str(price)) + self.cost_per_unit),
                    planned_risk=None if distance is None else units * (distance + self.cost_per_unit))
