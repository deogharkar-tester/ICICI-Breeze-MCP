"""Contract-level premium and open interest comparisons."""
from decimal import Decimal
from math import isfinite
from numbers import Real

from . import pcr, trading_calendar
from .exceptions import ValidationError


_PATTERNS = {(True, True): "LONG_BUILDUP", (False, True): "SHORT_BUILDUP",
             (True, False): "SHORT_COVERING", (False, False): "LONG_UNWINDING"}
_LABELS = (*_PATTERNS.values(), "NEUTRAL", "UNAVAILABLE")


def _chain(frame, daily):
    import pandas as pd

    fields = ["LTP", "OI"]
    if daily:
        fields.extend(["Previous Close", "Change in OI"])
    required = {"Strike Price", *(f"{side} {field}" for side in ("CE", "PE") for field in fields)}
    if (not isinstance(frame, pd.DataFrame) or frame.empty or not frame.columns.is_unique
            or not required.issubset(frame.columns)):
        raise ValidationError("Supply an advanced option chain with the required price and OI fields.")
    strikes = frame["Strike Price"]
    if not strikes.is_unique or any(not isinstance(k, Real) or isinstance(k, bool)
                                    or not isfinite(k) or k <= 0 for k in strikes):
        raise ValidationError("Expected unique positive option strikes.")
    return frame.set_index("Strike Price").sort_index()


def _value(raw, *, quantity=False, signed=False):
    import pandas as pd

    if pd.isna(raw):
        return None
    if (not isinstance(raw, Real) or isinstance(raw, bool) or not isfinite(raw)
            or (not signed and raw < 0) or (quantity and raw != int(raw))):
        raise ValidationError("Expected valid option premiums and whole open interest quantities.")
    return int(raw) if quantity else (Decimal(str(raw)) if raw else None)


def _compare(price, oi, reference, other, daily):
    price, reference = _value(price), _value(reference)
    oi = _value(oi, quantity=True)
    other = _value(other, quantity=True, signed=daily)
    change = None if price is None or reference is None else price - reference
    delta = None
    if oi is not None and other is not None:
        delta = other if daily else oi - other
        if oi - delta < 0:
            raise ValidationError("OI change implies negative starting open interest.")
    if change is None or delta is None:
        label = "UNAVAILABLE"
    elif not change or not delta:
        label = "NEUTRAL"
    else:
        label = _PATTERNS[change > 0, delta > 0]
    return float(change) if change is not None else None, delta, label


def calculate(chain, num_strikes, previous_chain):
    import pandas as pd

    pcr.validate_window(num_strikes)
    daily = previous_chain is None
    current = _chain(chain, daily)
    atm = chain.attrs.get("atm")
    if num_strikes is not None:
        if atm not in current.index:
            raise ValidationError("A strike window requires a listed ATM strike.")
        i = current.index.get_loc(atm)
        current = current.iloc[max(0, i-num_strikes):i+num_strikes+1].copy()
    report = {key: chain.attrs.get(key) for key in ("stock_code", "expiry", "spot", "atm", "checked_at")}
    report.update(basis="BROKER" if daily else "SNAPSHOT", strike_count=len(current))
    if not daily:
        previous = _chain(previous_chain, False)
        for key in ("stock_code", "expiry"):
            if not report[key] or report[key] != previous_chain.attrs.get(key):
                raise ValidationError("Both chains must identify the same underlying and expiry.")
        before = previous_chain.attrs.get("checked_at")
        if before is None or report["checked_at"] is None or not (
                trading_calendar._local(before) < trading_calendar._local(report["checked_at"])):
            raise ValidationError("Supply an earlier timestamped option chain.")
        report["previous_checked_at"] = before
        previous = previous.reindex(current.index)
    for side, key in (("CE", "call_counts"), ("PE", "put_counts")):
        price, oi = current[f"{side} LTP"], current[f"{side} OI"]
        if daily:
            base, other = current[f"{side} Previous Close"], current[f"{side} Change in OI"]
        else:
            base, other = previous[f"{side} LTP"], previous[f"{side} OI"]
        comparisons = [_compare(*row, daily) for row in zip(price, oi, base, other, strict=True)]
        changes, deltas, labels = zip(*comparisons)
        current[f"{side} Price Change"] = pd.array(changes, dtype="Float64")
        current[f"{side} OI Change"] = pd.array(deltas, dtype="Int64")
        current[f"{side} Buildup"] = labels
        report[key] = {label: labels.count(label) for label in _LABELS}
    broker_fields = {f"{side} Change in OI": f"{side} Broker OI Change" for side in ("CE", "PE")}
    report["strikes"] = current.rename(columns=broker_fields).reset_index()
    return report
