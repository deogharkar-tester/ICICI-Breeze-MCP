"""Replay-local capital and lot sizing. No broker balance or margin requests."""
from dataclasses import asdict, dataclass
from decimal import Decimal
from fractions import Fraction
from numbers import Integral

from ..charges import _amount
from ..exceptions import ValidationError
from ..sizing import _risk_lots


@dataclass(frozen=True)
class PositionSizing:
    units: int | None = 1
    lot_size: int = 1
    allocation_percent: Decimal | None = None
    risk_percent: Decimal | None = None
    compound: bool = False
    margin_percent: Decimal = Decimal(100)


def _units(value, field):
    if isinstance(value, bool) or not isinstance(value, Integral) or value <= 0:
        raise ValidationError(f"Use a positive integer {field}.")
    return int(value)


class CapitalSettings:
    def set_position_sizing(self, *, quantity=None, lots=None, lot_size=None, allocation_percent=None,
                            risk_percent=None, compound=False, margin_percent=100):
        """Replace sizing settings. Choose fixed units, lots, allocation or stop risk."""
        if sum(v is not None for v in (quantity, lots, allocation_percent, risk_percent)) != 1:
            raise ValidationError("Choose exactly one of quantity, lots, allocation_percent or risk_percent.")
        if type(compound) is not bool:
            raise ValidationError("Use a boolean compound setting.")
        with self._lock:
            if lot_size is None and self._contract:
                lot_size = self._contract.lot_size
        if lots is not None and lot_size is None:
            raise ValidationError("Supply lot_size for fixed lots.")
        lot_size = 1 if lot_size is None else _units(lot_size, "lot_size")
        if lots is not None:
            quantity = _units(lots, "lots") * lot_size
        if quantity is not None:
            quantity = _units(quantity, "quantity")
            if quantity % lot_size:
                raise ValidationError("Quantity must be a multiple of lot_size.")
        if allocation_percent is not None:
            allocation_percent = _amount(allocation_percent, "allocation_percent", positive=True, percent=True)
        if risk_percent is not None:
            risk_percent = _amount(risk_percent, "risk_percent", positive=True, percent=True)
        margin = _amount(margin_percent, "margin_percent", positive=True, percent=True)
        with self._lock:
            self._sizing = PositionSizing(quantity, lot_size, allocation_percent, risk_percent,
                                          compound, margin)

    def get_position_sizing(self):
        """Return the configured sizing plan with fixed lots converted to units."""
        with self._lock:
            return asdict(self._effective_sizing())

    def _effective_sizing(self):
        if self._contract:
            return self._contract.sizing(self._sizing)
        return self._sizing or PositionSizing()

    def clear_position_sizing(self):
        """Restore one unit and full entry-value margin."""
        with self._lock:
            self._sizing = None


class CapitalLedger:
    def get_capital_status(self):
        """Account values based on realized results and entry-value margin."""
        balance = self._initial_capital + self._realized - self._total_charges
        margin = self._margin
        available = balance - margin
        utilization = margin * 100 / balance if balance > 0 else None
        return dict(initial_capital=self._initial_capital, balance=balance, margin_used=margin,
                    available_capital=available, margin_utilization=utilization)

    def _fixed_margin(self, direction):
        if self._contract and (self._contract.instrument == "FUT" or direction < 0):
            return self._contract.margin_per_lot
        return None

    def _entry_units(self, price, rates):
        """Resolve automatic sizing on the opening fill, before any intrabar movement."""
        plan = self._sizing
        if not self._can_arm(price, self._direction):
            return 0, "Invalid exit levels or unavailable ATR"
        balance = self._initial_capital + self._realized - self._total_charges
        if balance <= 0:
            return 0, "Insufficient capital"
        base = balance if plan.compound else self._initial_capital
        lot_margin = Fraction(price) * Fraction(plan.margin_percent) * plan.lot_size / 100
        fixed = self._fixed_margin(self._direction)
        if fixed:
            lot_margin = Fraction(fixed)
        affordable = Fraction(balance) // lot_margin
        if plan.risk_percent is not None:
            stop, _ = self._levels(price, self._direction)
            if (price - stop) * self._direction <= 0:
                return 0, "Stop distance must be positive"
            lots = _risk_lots(Fraction(base), Fraction(plan.risk_percent),
                              Fraction(abs(price - stop)), plan.lot_size)
        else:
            budget = Fraction(base) * Fraction(plan.allocation_percent) / 100
            lots = budget // lot_margin
        # Per-order fees include fixed amounts and rounded turnover charges.
        # Find the largest whole-lot quantity that leaves enough cash for both.
        upper = min(lots, affordable)
        lower = 0
        candidate = upper
        while lower < upper:
            fees = self._charges("BUY" if self._direction > 0 else "SELL", candidate * plan.lot_size, price, rates)
            if candidate * lot_margin + Fraction(fees["total_charges"]) <= Fraction(balance):
                lower = candidate
            else:
                upper = candidate - 1
            candidate = (lower + upper + 1) // 2
        units = lower * plan.lot_size
        return units, None if units else "Budget cannot cover one lot"

    def _project_fill(self, signed, price):
        """Return prospective basis, realized P&L and margin without committing a reversal."""
        old, new = self._net, self._net + signed
        realized, average = self._realized, self._average
        rate = self._sizing.margin_percent / 100
        if old * signed >= 0:
            average = (average * abs(old) + price * abs(signed)) / abs(new)
            margin = self._margin + price * abs(signed) * rate
        else:
            closed = min(abs(old), abs(signed))
            realized += (price - average) * closed * (1 if old > 0 else -1)
            if not new:
                average = margin = Decimal(0)
            elif new * old < 0:
                average = price
                margin = price * abs(new) * rate
            else:
                margin = self._margin * abs(new) / abs(old)
        fixed = self._fixed_margin(new)
        if fixed:
            margin = fixed * (abs(new) // self._sizing.lot_size)
        return average, realized, margin
