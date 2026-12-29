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
