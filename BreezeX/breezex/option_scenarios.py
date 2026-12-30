"""Revalue a fixed basket at hypothetical prices up to its first expiry."""
from collections.abc import Mapping
from datetime import timedelta
from decimal import Decimal, localcontext
from itertools import product
from math import exp, isfinite, log, sqrt

from . import option_selection, trading_calendar, volatility
from .exceptions import ValidationError
from .option_capital import _money
from .orders import _price

_YEAR = 365 * 86400
_PAISE = Decimal("0.01")


def _axis(values, label):
    if not isinstance(values, (list, tuple)):
        values = (values,)
    if not values:
        raise ValidationError(f"Supply at least one {label}.")
    return values


def _mark(row, spot, years, sigma, rate, dividend):
    if row["instrument"] == "EQ":
        return spot
    strike = row["strike"]
    call = row["instrument"] == "CE"
    if not years:
        return max(Decimal(0), spot - strike if call else strike - spot)
    try:
        width = sigma * sqrt(years)
        stock = float(spot) * exp(-dividend * years)
        bond = float(strike) * exp(-rate * years)
        if not spot:
            value = 0 if call else bond
        else:
            d1 = log(stock / bond) / width + width / 2
            d2 = d1 - width
            sign = 1 if call else -1
            value = sign * (stock * volatility.cdf(sign*d1) - bond * volatility.cdf(sign*d2))
    except (ValueError, OverflowError, ZeroDivisionError):
        raise ValidationError("Scenario inputs exceed the pricing model range.") from None
    if not isfinite(value):
        raise ValidationError("Non-finite scenario price.")
    return Decimal(str(max(0, value)))


def simulate(plan, client, prices, *, days_forward, iv_shifts, iv, spot_price, premiums, deltas,
             total_costs, as_of, expiry=False):
    import pandas as pd

    spots = [_money(x, zero=True) for x in _axis(prices, "scenario price")]
    shifts = [volatility.number(x, "IV shift") for x in _axis(iv_shifts, "IV shift")]
    costs = _money(total_costs, zero=True)
    start = trading_calendar._local(as_of)
    index = plan.config.exchange == "INDEX"
    rate, dividend = plan.config.risk_free_rate, plan.config.dividend_yield
    rows = option_selection.resolve_legs(plan, client, spot_price, premiums, deltas,
                                         include_prices=True, as_of=start)
    closes, entries = {}, {}
    for name, row in rows.items():
        if row["instrument"] == "EQ":
            entries[name] = row["entry_price"]
            continue
        entries[name] = _price(row["premium"], row["tick_size"], "premium")
        closes[name] = volatility.timing(row["expiry"], start, index)[1]
    first = min(closes.values())
    horizons = [first] if expiry else []
    if not expiry:
        for value in _axis(days_forward, "time horizon"):
            days = volatility.number(value, "days forward")
            if not 0 <= days <= (first - start).total_seconds() / 86400:
                raise ValidationError("Use a horizon from valuation time through the first expiry.")
            horizons.append(start + timedelta(days=days))

    sigmas = {}
    base = next(iter(rows.values()))["spot_price"]
    earliest = min(horizons)
    for name, close in closes.items():
        if close <= earliest:
            continue
        if rate is None:
            raise ValidationError("Supply risk_free_rate to price unexpired options.")
        row = rows[name]
        if iv is None:
            if base is None:
                base = option_selection._spot(plan, client, None, True)
            sigma = volatility.single(float(base), float(row["strike"]), float(entries[name]), row["instrument"],
                                      row["expiry"], rate, dividend, start, index)
        else:
            sigma = iv.get(row["symbol"]) if isinstance(iv, Mapping) else iv
        sigmas[name] = volatility.number(sigma, f"IV for {name}", True)
        for shift in shifts:
            volatility.number(sigmas[name] + shift, f"shifted IV for {name}", True)

    records = []
    with localcontext() as ctx:
        ctx.prec = 40
        for when, shift, spot in product(horizons, shifts, spots):
            marks, pnl = {}, {}
            for name, row in rows.items():
                years = (closes[name] - when).total_seconds() / _YEAR if name in closes else 0
                sigma = sigmas[name] + shift if years else None
                mark = _mark(row, spot, years, sigma, rate, dividend)
                marks[name] = mark
                pnl[name] = (mark - entries[name]) * row["units"]
            gross = sum(pnl.values())
            records.append(dict(spot=spot, valuation_time=when, iv_shift=shift,
                                gross_pnl=gross.quantize(_PAISE), total_costs=costs,
                                pnl=(gross - costs).quantize(_PAISE), leg_prices=marks, leg_pnl=pnl))
    frame = pd.DataFrame(records)
    frame.attrs.update(name=plan.name, symbol=plan.symbol, currency="INR", as_of=start,
                       first_expiry=first, spot_price=base, legs=rows, base_iv=sigmas, risk_free_rate=rate,
                       dividend_yield=dividend)
    return frame
