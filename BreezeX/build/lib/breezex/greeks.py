"""Per-unit European sensitivities for a long option."""
from decimal import Decimal
from math import exp, isfinite, log, pi, sqrt
from numbers import Real

from . import contracts, volatility as vol
from .exceptions import MarketDataUnavailableError, ValidationError

NAMES = ("delta", "gamma", "theta", "vega", "rho")


def _side(option_type):
    side = contracts.SIDES.get(str(option_type).strip().upper())
    if not side:
        raise ValidationError("Use CE, PE, CALL or PUT.")
    return side


def _values(s, k, side, sigma, t, r, q):
    sign = 1 if side == "call" else -1
    root = sqrt(t)
    width = sigma * root
    try:
        dq, dr = exp(-q*t), exp(-r*t)
        d1 = (log(s) - log(k) + (r-q)*t) / width + width/2
        d2 = d1 - width
        density = exp(-d1*d1/2) / sqrt(2*pi)
        delta = sign*dq*vol.cdf(sign*d1)
        bond = sign*k*dr*vol.cdf(sign*d2)
        gamma = dq*density / (s*width)
        theta = (-s*dq*density*sigma/(2*root) + q*s*delta - r*bond) / 365
        vega = s*dq*density*root / 100
        rho = t*bond / 100
    except (OverflowError, ZeroDivisionError):
        raise ValidationError("Greek inputs exceed numeric range.") from None
    values = (delta, gamma, theta, vega, rho)
    if not all(map(isfinite, values)):
        raise ValidationError("Non-finite Greek result.")
    return values


def single(spot, strike, option_type, expiry, iv, premium, rate, dividend, as_of, is_index):
    if (iv is None) == (premium is None):
        raise ValidationError("Supply exactly one of iv or option_price.")
    side = _side(option_type)
    spot = vol.number(spot, "spot", True)
    strike = vol.number(strike, "strike", True)
    rate, dividend = vol.rates(rate, dividend)
    start, end, years = vol.timing(expiry, as_of, is_index)
    if iv is None:
        iv, status = vol.solve(spot, strike, vol.number(premium, "premium", True),
                               side, years, rate, dividend)
        if not iv:
            raise MarketDataUnavailableError(f"Cannot compute Greeks ({status}).")
    iv = vol.number(iv, "IV", True)
    values = _values(spot, strike, side, iv, years, rate, dividend)
    return dict(zip(NAMES, values), iv=iv, as_of=start, expiry_time=end)


def add_columns(frame):
    """Enrich a newly calculated IV frame, preserving unsolved legs as null."""
    import pandas as pd
    meta = frame.attrs
    for prefix, side in (("CE", "call"), ("PE", "put")):
        rows = []
        for strike, iv in zip(frame["Strike Price"], frame[prefix + " IV"]):
            if pd.isna(iv) or iv <= 0:
                rows.append((None,) * len(NAMES))
            else:
                rows.append(_values(meta["spot"], strike, side, iv, meta["time_to_expiry_years"],
                                    meta["risk_free_rate"], meta["dividend_yield"]))
        for name, values in zip(NAMES, zip(*rows)):
            frame[prefix + " " + name.title()] = pd.array(values, dtype="Float64")
    return frame


def select(chain, option_type, target_delta, tolerance):
    import pandas as pd
    prefix = "CE" if _side(option_type) == "call" else "PE"
    column = prefix + " Delta"
    target = vol.number(target_delta, "target delta")
    if not 0 < abs(target) < 1 or (prefix == "CE" and target < 0):
        raise ValidationError("Use a delta magnitude between 0 and 1, or a signed put delta.")
    if tolerance is not None and vol.number(tolerance, "tolerance") < 0:
        raise ValidationError("Tolerance must be nonnegative.")
    if (not isinstance(chain, pd.DataFrame) or not chain.columns.is_unique
            or not {"Strike Price", column}.issubset(chain.columns)
            or not chain["Strike Price"].is_unique):
        raise ValidationError("Supply a Greeks chain with unique strikes.")
    target = abs(target) if prefix == "CE" else -abs(target)
    candidates = []
    for strike, delta in zip(chain["Strike Price"], chain[column]):
        if pd.isna(delta):
            continue
        if not isinstance(delta, Real) or not isfinite(delta) or delta * target < 0:
            raise ValidationError("Invalid signed delta.")
        distance = float(abs(Decimal(str(delta)) - Decimal(str(target))))
        candidates.append((distance, vol.number(strike, "strike", True), float(delta)))
    if not candidates:
        raise MarketDataUnavailableError("No usable deltas for this option side.")
    error, strike, delta = min(candidates)
    if tolerance is not None and error > tolerance:
        raise MarketDataUnavailableError("No delta within the requested tolerance.")
    return dict(strike=strike, delta=delta, target_delta=target, distance=error,
                option_type=prefix, expiry=chain.attrs.get("expiry"), stock_code=chain.attrs.get("stock_code"))
