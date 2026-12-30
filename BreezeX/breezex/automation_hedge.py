"""Opt-in Delta hedging for PAPER option baskets using a pinned listed future."""
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from decimal import Decimal
from math import fsum, isfinite

from . import trading_calendar as calendar, volatility
from .automation_fno import Contract
from .exceptions import ValidationError
from .pricing import _number

HEDGE = "delta_hedge"


@dataclass(frozen=True, slots=True)
class DeltaHedge:
    contract: Contract
    max_lots: int
    risk_free_rate: float
    dividend_yield: float
    iv: float | None
    target_delta: float
    delta_band: float
    cooldown_seconds: float
    option_delta: float | None = None
    units: int = 0
    last_fill: datetime | None = None
    realized: Decimal = Decimal(0)

    @classmethod
    def configure(cls, contract, max_lots, rate, dividend, iv, target, band, cooldown):
        if type(max_lots) is not int or max_lots < 1:
            raise ValidationError("Set a positive whole max_lots for the futures hedge.")
        rate, dividend = volatility.rates(rate, dividend)
        sigma = None if iv is None else volatility.number(iv, "IV", True)
        target = volatility.number(target, "target Delta")
        band = volatility.number(band, "Delta band")
        cooldown = volatility.number(cooldown, "cooldown seconds")
        if band < 0 or cooldown < 0:
            raise ValidationError("Use nonnegative Delta band and cooldown.")
        return cls(contract, max_lots, rate, dividend, sigma, target, band, cooldown)

    def reset(self):
        return replace(self, option_delta=None, units=0, last_fill=None, realized=Decimal(0))

    def snapshot(self):
        result = asdict(self)
        result["net_delta"] = None if self.option_delta is None else self.option_delta + self.units
        result["lots"] = self.units // self.contract.lot_size
        return result

    def spot(self, client, definition, now):
        age = min(5, definition.config.max_age_seconds)
        tick = client.get_cached_tick(definition.symbol, max_age_seconds=age)
        stamp = tick.get("last_trade_time") if tick else None
        if (not isinstance(stamp, datetime) or stamp.utcoffset() is None
                or not 0 <= (now-stamp).total_seconds() <= age):
            raise ValidationError("STALE_HEDGE_SPOT")
        return float(_number(tick["ltp"]))

    def evaluate(self, basket, definition, positions, prices, now):
        spot = self.spot(basket.client, definition, now)
        sides = {leg.name: leg.route.product for leg in basket.legs}
        contributions = []
        for position, price in zip(positions, prices, strict=True):
            contract = position.contract
            if self.contract.expiry < contract.expiry or contract.index != self.contract.index:
                raise ValidationError("Choose a matching future that expires on or after the options.")
            result = basket.client.calculate_greeks(
                spot, float(contract.strike), sides[position.name], contract.expiry,
                iv=self.iv, option_price=float(price) if self.iv is None else None,
                risk_free_rate=self.risk_free_rate, dividend_yield=self.dividend_yield,
                as_of=now, is_index=contract.index)
            contributions.append(result["delta"] * position.units)
        delta = fsum(contributions)
        if not isfinite(delta):
            raise ValidationError("Invalid hedge Delta.")
        state = replace(self, option_delta=delta)
        gap = self.target_delta - delta
        lot = self.contract.lot_size
        desired = min(self.max_lots, max(-self.max_lots, round(gap / lot))) * lot
        if (abs(gap - self.units) <= self.delta_band or abs(gap - desired) >= abs(gap - self.units)
                or (self.last_fill and (now-self.last_fill).total_seconds() < self.cooldown_seconds)):
            desired = self.units
        return state, desired, spot
