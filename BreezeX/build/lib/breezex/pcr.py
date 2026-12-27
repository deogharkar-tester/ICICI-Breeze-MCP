"""Put/call ratios over matched observations from one advanced chain."""
from math import isfinite
from numbers import Real

from .exceptions import ValidationError


def validate_window(num_strikes):
    if num_strikes is not None and (type(num_strikes) is not int or num_strikes < 0):
        raise ValidationError("Use a nonnegative strike count or None.")


def calculate(chain, num_strikes):
    import pandas as pd

    validate_window(num_strikes)
    columns = ["Strike Price", "Status", "CE OI", "PE OI", "CE Volume", "PE Volume"]
    if (not isinstance(chain, pd.DataFrame) or chain.empty or not chain.columns.is_unique
            or not set(columns).issubset(chain.columns) or "atm" not in chain.attrs):
        raise ValidationError("Supply a nonempty advanced option chain with ATM metadata.")
    strikes = chain["Strike Price"]
    if (not strikes.is_unique or not strikes.map(
            lambda x: isinstance(x, Real) and not isinstance(x, bool) and isfinite(x) and x > 0).all()
            or chain.attrs["atm"] not in strikes.values):
        raise ValidationError("Expected unique positive strikes including ATM.")

    frame = chain[columns].sort_values("Strike Price").reset_index(drop=True)
    if num_strikes is not None:
        i = frame.index[frame["Strike Price"] == chain.attrs["atm"]][0]
        frame = frame.iloc[max(0, i-num_strikes):i+num_strikes+1].reset_index(drop=True)
    report = {key: chain.attrs.get(key) for key in ("stock_code", "expiry", "spot", "atm", "checked_at")}
    report["strike_count"] = len(frame)
    paired = frame["Status"].eq("paired")
    for label in ("OI", "Volume"):
        key = label.lower()
        ce, pe = frame["CE " + label], frame["PE " + label]
        valid = paired & ce.notna() & pe.notna()
        for series in (ce, pe):
            if not series[valid].map(lambda x: isinstance(x, Real) and not isinstance(x, bool)
                                     and isfinite(x) and x >= 0 and int(x) == x).all():
                raise ValidationError("Expected nonnegative whole quantities.")
        calls = sum(map(int, ce[valid])) if valid.any() else None
        puts = sum(map(int, pe[valid])) if valid.any() else None
        report["call_" + key] = calls
        report["put_" + key] = puts
        report[key + "_strikes"] = int(valid.sum())
        report[key + "_pcr"] = puts / calls if calls else None
        frame[label + " PCR"] = [p / c if ok and c else float("nan")
                                for c, p, ok in zip(ce, pe, valid.fillna(False))]
    report["strikes"] = frame
    return report
