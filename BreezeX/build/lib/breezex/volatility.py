"""European Black-Scholes-Merton inversion. Rates and volatility are annual decimals."""
from datetime import date, datetime
from math import erfc, exp, isfinite, log, sqrt
from numbers import Real

from . import contracts, trading_calendar as cal
from .exceptions import InvalidExpiryError, MarketDataUnavailableError, ValidationError


def number(value, label, positive=False):
    if (isinstance(value, bool) or not isinstance(value, Real) or not isfinite(value)
            or (positive and value <= 0)):
        raise ValidationError(f"Invalid {label}.")
    return float(value)


def rates(rate, dividend):
    return number(rate, "risk-free rate"), number(dividend, "dividend yield")


def timing(expiry, as_of, is_index):
    if type(is_index) is not bool:
        raise ValidationError("Specify whether the underlying is an index.")
    if isinstance(expiry, str):
        try:
            expiry = date.fromisoformat(expiry)
        except ValueError:
            raise InvalidExpiryError("Supply an ISO expiry date.") from None
    if type(expiry) is not date:
        raise InvalidExpiryError("Supply an explicit expiry date.")
    close = cal.session_close(expiry, "NFO", expiry if is_index else None)
    end = datetime.combine(expiry, close, cal.IST)
    start = cal._local(as_of)
    years = (end - start).total_seconds() / (365 * 86400)
    if not isfinite(years) or years <= 0:
        raise InvalidExpiryError("Valuation must precede the scheduled expiry close.")
    return start, end, years


def cdf(x):
    return erfc(-x / sqrt(2)) / 2


def solve(spot, strike, premium, side, years, rate, dividend):
    """Bisect in total standard deviation, pricing the OTM leg to avoid cancellation."""
    try:
        s, k = spot * exp(-dividend * years), strike * exp(-rate * years)
    except OverflowError:
        raise ValidationError("Discount factors outside numeric range.") from None
    if not (0 < s < float("inf") and 0 < k < float("inf")):
        raise ValidationError("Discounted prices outside numeric range.")
    lower = max(0, s - k if side == "call" else k - s)
    upper = s if side == "call" else k
    if premium < lower or premium >= upper:
        return None, "outside_bounds"
    if premium == lower:
        return 0.0, "lower_bound"
    target = premium - lower
    small, large = sorted((s, k))
    m = log(small) - log(large)
    lo, hi = 0.0, 10 * sqrt(years)
    def price_at(width):
        d1 = m / width + width / 2
        return small * cdf(d1) - large * cdf(d1 - width)

    if price_at(hi) < target:
        return None, "above_limit"
    for _ in range(80):
        width = (lo + hi) / 2
        if width == lo or width == hi:
            break
        price = price_at(width)
        if price == target:
            return width / sqrt(years), "ok"
        if price < target:
            lo = width
        else:
            hi = width
    return (lo + hi) / (2 * sqrt(years)), "ok"


def single(spot_price, strike, option_price, option_type, expiry, rate, dividend, as_of, is_index):
    side = contracts.SIDES.get(str(option_type).strip().upper())
    if not side:
        raise ValidationError("Use CE, PE, CALL or PUT.")
    _, _, years = timing(expiry, as_of, is_index)
    iv, status = solve(number(spot_price, "spot", True), number(strike, "strike", True),
                       number(option_price, "premium", True), side, years, *rates(rate, dividend))
    if iv is None:
        raise MarketDataUnavailableError(f"Cannot infer IV ({status}).")
    return iv


def chain_iv(chain, rate, dividend, as_of, is_index):
    import pandas as pd
    rate, dividend = rates(rate, dividend)
    if (not isinstance(chain, pd.DataFrame) or chain.empty or not chain.columns.is_unique
            or not {"Strike Price", "CE LTP", "PE LTP"}.issubset(chain.columns)
            or not chain["Strike Price"].is_unique):
        raise ValidationError("Supply an advanced option chain with unique strikes.")
    meta = chain.attrs
    spot = number(meta.get("spot"), "spot", True)
    if as_of is None:
        as_of = meta.get("checked_at")
        if as_of is None:
            raise ValidationError("Supply as_of for a chain without checked_at.")
    start, end, years = timing(meta.get("expiry"), as_of, is_index)
    result = chain.copy()
    strikes = [number(k, "strike", True) for k in chain["Strike Price"]]
    atm = meta.get("atm")
    if atm not in strikes:
        raise ValidationError("Include the ATM strike and metadata.")
    legs = []
    for prefix, side in (("CE", "call"), ("PE", "put")):
        values, statuses = [], []
        for strike, premium in zip(strikes, chain[prefix + " LTP"]):
            if pd.isna(premium) or premium == 0:
                value, status = None, "missing_premium"
            else:
                value, status = solve(spot, strike, number(premium, "premium", True),
                                      side, years, rate, dividend)
            values.append(value)
            statuses.append(status)
        result[prefix + " IV"] = pd.array(values, dtype="Float64")
        result[prefix + " IV Status"] = statuses
        legs.append(values[strikes.index(atm)])
    mean = sum(legs) / 2 if None not in legs else None
    result.attrs.update(is_index=is_index, atm_ce_iv=legs[0], atm_pe_iv=legs[1], atm_iv=mean,
                        as_of=start, expiry_time=end, time_to_expiry_years=years,
                        risk_free_rate=rate, dividend_yield=dividend)
    return result
