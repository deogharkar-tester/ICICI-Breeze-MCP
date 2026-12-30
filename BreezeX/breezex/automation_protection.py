"""Local point-based exit thresholds for long PAPER positions."""
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal

from .exceptions import ValidationError
from .orders import _price

_PENNY = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class Protection:
    stoploss: Decimal | None
    target: Decimal | None
    trail_amount: Decimal | None
    step: Decimal | None
    entry: Decimal | None = None
    peak: Decimal | None = None
    last_trade_time: datetime | None = None
    triggered: str | None = None

    @classmethod
    def configure(cls, stoploss, target, trail_amount, step):
        if stoploss is None and target is None and trail_amount is None:
            raise ValidationError("Supply a stoploss, target or trail_amount in points.")
        if step is not None and trail_amount is None:
            raise ValidationError("A trailing step requires trail_amount.")
        return cls(*(_price(value, _PENNY, label) if value is not None else None
                     for label, value in (("stoploss", stoploss), ("target", target),
                                          ("trail_amount", trail_amount), ("step", step))))

    def reset(self):
        return Protection(self.stoploss, self.target, self.trail_amount, self.step)

    def levels(self):
        if self.entry is None:
            return None, None, None
        fixed = self.entry - self.stoploss if self.stoploss else None
        target = self.entry + self.target if self.target else None
        trailing = None
        if self.trail_amount:
            advance = self.peak - self.entry
            if self.step:
                advance = (advance // self.step) * self.step
            trailing = self.entry + advance - self.trail_amount
        return fixed, target, trailing

    def snapshot(self):
        fixed, target, trailing = self.levels()
        stop = max((x for x in (fixed, trailing) if x is not None), default=None)
        return dict(stoploss=self.stoploss, target=self.target, trail_amount=self.trail_amount,
                    step=self.step, entry_price=self.entry, high_watermark=self.peak,
                    stop_price=stop, target_price=target, trailing_price=trailing,
                    last_trade_time=self.last_trade_time, triggered=self.triggered)

    def observe(self, price, stamp):
        state = replace(self, peak=max(self.peak, price), last_trade_time=stamp)
        if state.triggered:
            return state
        fixed, target, trailing = state.levels()
        if trailing is not None and price <= trailing and (fixed is None or trailing > fixed):
            return replace(state, triggered="TRAILING_STOPLOSS")
        if fixed is not None and price <= fixed:
            return replace(state, triggered="STOPLOSS")
        if target is not None and price >= target:
            return replace(state, triggered="TARGET")
        return state


@dataclass(frozen=True, slots=True)
class PremiumProtection:
    """Basket thresholds in reduced-ratio points or percent of the entry premium."""
    stoploss: Decimal | None
    target: Decimal | None
    unit: str
    entry: Decimal | None = None
    current: Decimal | None = None
    last_trade_time: datetime | None = None
    triggered: str | None = None

    @classmethod
    def configure(cls, stoploss, target, unit):
        if not isinstance(unit, str) or unit.strip().upper() not in ("POINTS", "PERCENT"):
            raise ValidationError("Choose POINTS or PERCENT for combined premium protection.")
        values = Protection.configure(stoploss, target, None, None)
        return cls(values.stoploss, values.target, unit.strip().upper())

    def reset(self):
        return PremiumProtection(self.stoploss, self.target, self.unit)

    def start(self, debit):
        if self.unit == "PERCENT" and debit == 0:
            raise ValidationError("Percentage protection requires a nonzero net entry premium.")
        return replace(self.reset(), entry=debit, current=debit)

    def levels(self):
        if self.entry is None:
            return None, None
        scale = abs(self.entry) / 100 if self.unit == "PERCENT" else Decimal(1)
        return (self.entry - self.stoploss * scale if self.stoploss else None,
                self.entry + self.target * scale if self.target else None)

    def observe(self, debit, stamp, *, prefix="PREMIUM"):
        stop, target = self.levels()
        reason = self.triggered
        if not reason:
            if stop is not None and debit <= stop:
                reason = prefix + "_STOPLOSS"
            elif target is not None and debit >= target:
                reason = prefix + "_TARGET"
        return replace(self, current=debit, last_trade_time=stamp, triggered=reason)

    def snapshot(self):
        stop, target = self.levels()
        # Keep the display convention fixed even when the spread crosses zero.
        side = None if self.entry is None else ("CREDIT" if self.entry < 0 else "DEBIT")
        sign = -1 if side == "CREDIT" else 1
        def display(value):
            return sign * value if value is not None else None
        return dict(unit=self.unit, stoploss=self.stoploss, target=self.target, side=side,
                    entry_premium=display(self.entry), current_premium=display(self.current),
                    stop_premium=display(stop), target_premium=display(target),
                    last_trade_time=self.last_trade_time, triggered=self.triggered)
