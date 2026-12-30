"""Signed portfolio sensitivities for one underlying and any number of expiries."""
from collections.abc import Mapping
from math import fsum, isfinite

from . import greeks, option_selection, trading_calendar, volatility
from .exceptions import MarketDataUnavailableError, ValidationError


def aggregate(plan, client, spot_price, iv, premiums, deltas, as_of):
    config = plan.config
    if config.risk_free_rate is None:
        raise ValidationError("Supply risk_free_rate as an annual decimal for strategy Greeks.")
    if not plan.legs:
        raise ValidationError("Add at least one option before calculating strategy Greeks.")
    if iv is not None:
        if premiums is not None and not any(leg.premium is not None for leg in plan.legs):
            raise ValidationError("Use IV or premiums for valuation. Premium selectors may also need prices.")
        if isinstance(iv, Mapping):
            iv = {key: volatility.number(value, "IV", True) for key, value in iv.items()}
        else:
            iv = volatility.number(iv, "IV", True)
    stamp = trading_calendar._local(as_of)
    spot = option_selection._spot(plan, client, spot_price, True)
    rows = option_selection.resolve_legs(plan, client, spot, premiums, deltas,
                                         include_prices=iv is None, iv=iv, as_of=stamp)
    legs = {}
    for name, row in rows.items():
        if row["instrument"] == "EQ":
            unit = dict.fromkeys(greeks.NAMES, 0.0)
            unit["delta"] = 1.0
            sigma = None
        else:
            sigma = iv.get(row["symbol"]) if isinstance(iv, Mapping) else iv
            if iv is not None and sigma is None:
                raise ValidationError(f"Missing IV for {name} ({row['symbol']}).")
            try:
                result = client.calculate_greeks(
                    float(spot), float(row["strike"]), row["instrument"], row["expiry"],
                    iv=sigma, option_price=float(row["premium"]) if iv is None else None,
                    risk_free_rate=config.risk_free_rate, dividend_yield=config.dividend_yield,
                    as_of=stamp, is_index=config.exchange == "INDEX")
            except MarketDataUnavailableError as exc:
                raise MarketDataUnavailableError(f"Cannot value {name} ({row['symbol']}): {exc}") from exc
            unit = {key: result[key] for key in greeks.NAMES}
            sigma = result["iv"]
        weighted = {key: value * row["units"] for key, value in unit.items()}
        if not all(map(isfinite, weighted.values())):
            raise ValidationError(f"Non-finite exposure for {name}.")
        if "delta" in row:
            row["selection_delta"] = row.pop("delta")
        legs[name] = dict(row, iv=sigma, per_unit=unit, **weighted)
    totals = {key: fsum(leg[key] for leg in legs.values()) for key in greeks.NAMES}
    return dict(name=plan.name, symbol=plan.symbol, spot_price=spot, as_of=stamp,
                risk_free_rate=config.risk_free_rate, dividend_yield=config.dividend_yield,
                legs=legs, **totals)
