"""Expiry intrinsic payouts in strike points times reported open interest."""
from decimal import Decimal
from math import isfinite
from numbers import Real

from .exceptions import MarketDataUnavailableError, ValidationError


def calculate(chain, allow_partial):
    import pandas as pd

    fields = ["Strike Price", "Status", "CE OI", "PE OI"]
    if type(allow_partial) is not bool:
        raise ValidationError("allow_partial must be boolean.")
    if (not isinstance(chain, pd.DataFrame) or chain.empty or not chain.columns.is_unique
            or not set(fields).issubset(chain.columns)):
        raise ValidationError("Supply a nonempty advanced option chain for one expiry.")
    strikes = chain["Strike Price"]
    if not strikes.is_unique or not strikes.map(
            lambda x: isinstance(x, Real) and not isinstance(x, bool) and isfinite(x) and x > 0).all():
        raise ValidationError("Expected unique positive strikes.")
    if not chain.Status.isin(["paired", "call_only", "put_only"]).all():
        raise ValidationError("Invalid option pairing status.")
    for column in ("CE OI", "PE OI"):
        if not chain[column].dropna().map(lambda x: isinstance(x, Real) and not isinstance(x, bool)
                                         and isfinite(x) and x >= 0 and int(x) == x).all():
            raise ValidationError("Expected nonnegative whole open interest.")

    paired = chain.Status.eq("paired") & chain[["CE OI", "PE OI"]].notna().all(axis=1)
    data = chain.loc[paired, fields].sort_values("Strike Price")
    available = chain.attrs.get("returned_strikes", len(chain))
    partial = len(data) != len(chain) or available != len(chain)
    if partial and not allow_partial:
        raise MarketDataUnavailableError("Use an unsliced chain with both OI values or set allow_partial=True.")
    if len(data) < 2:
        raise MarketDataUnavailableError("At least two paired strikes with OI are required.")

    legs = [(Decimal(str(k)), int(c), int(p)) for k, _, c, p in data.itertuples(index=False, name=None)]
    if not any(c or p for _, c, p in legs):
        raise MarketDataUnavailableError("No positive open interest in this chain.")

    # Sweep from low to high. Only calls below and puts above settlement pay.
    put_qty = sum(p for _, _, p in legs)
    put_value = sum(k * p for k, _, p in legs)
    call_qty = call_value = 0
    rows = []
    for k, c, p in legs:
        put_qty -= p
        put_value -= k * p
        calls = k * call_qty - call_value
        puts = put_value - k * put_qty
        rows.append((k, calls, puts, calls + puts))
        call_qty += c
        call_value += k * c

    minimum = min(row[3] for row in rows)
    ties = [float(k) for k, _, _, total in rows if total == minimum]
    payouts = pd.DataFrame(rows, columns=["Strike Price", "CE Payout", "PE Payout", "Total Payout"])
    report = {key: chain.attrs.get(key) for key in ("stock_code", "expiry", "spot", "atm", "checked_at")}
    report.update(max_pain=ties[0], tied_strikes=ties, min_payout=float(minimum),
                  strike_count=len(data), returned_strikes=available, partial=partial,
                  payouts=payouts.astype(float))
    return report
