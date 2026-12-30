"""IV across listed strikes and expiries, using BreezeX IV chain snapshots."""
from datetime import date
from math import isclose

from . import greeks, volatility
from .exceptions import MarketDataUnavailableError, ValidationError


def _snapshot(chain):
    import pandas as pd

    columns = ["Strike Price", "CE IV", "PE IV"]
    if (not isinstance(chain, pd.DataFrame) or chain.empty or not chain.columns.is_unique
            or not set(columns).issubset(chain.columns)):
        raise ValidationError("Supply a nonempty BreezeX IV chain.")
    meta = chain.attrs
    if meta.get("as_of") is None:
        raise ValidationError("Supply an IV chain with a valuation timestamp.")
    stamp, close, years = volatility.timing(meta.get("expiry"), meta["as_of"], meta.get("is_index"))
    spot = volatility.number(meta.get("spot"), "spot", True)
    atm = volatility.number(meta.get("atm"), "ATM strike", True)
    frame = chain[columns].copy()
    frame["Strike Price"] = [volatility.number(k, "strike", True) for k in frame["Strike Price"]]
    if not frame["Strike Price"].is_unique or atm not in frame["Strike Price"].values:
        raise ValidationError("Expected unique strikes including the ATM strike.")
    frame = frame.sort_values("Strike Price").reset_index(drop=True)
    for col in columns[1:]:
        values = [None if pd.isna(x) else volatility.number(x, col) for x in frame[col]]
        if any(x is not None and x < 0 for x in values):
            raise ValidationError("Negative IV in option chain.")
        frame[col] = pd.array(values, dtype="Float64")
    row = frame.loc[frame["Strike Price"] == atm].iloc[0]
    call, put = row["CE IV"], row["PE IV"]
    if pd.isna(call) or pd.isna(put) or min(call, put) <= 0:
        raise MarketDataUnavailableError("Both ATM options need positive IV.")
    info = dict(stock_code=meta.get("stock_code"), expiry=close.date().isoformat(),
                as_of=stamp, spot=spot, atm=atm, atm_ce_iv=float(call), atm_pe_iv=float(put),
                atm_iv=float((call + put) / 2), days_to_expiry=years * 365)
    frame.attrs.update(time_to_expiry_years=years, **info)
    return info, frame


def validate_skew(target_delta, tolerance):
    target = volatility.number(target_delta, "target Delta", True)
    if target > .5 or not 0 <= volatility.number(tolerance, "Delta tolerance") < 1:
        raise ValidationError("Use a Delta magnitude up to 0.5 and tolerance in [0, 1).")


def skew(chain, target_delta, tolerance):
    validate_skew(target_delta, tolerance)
    info, frame = _snapshot(chain)
    volatility.rates(frame.attrs.get("risk_free_rate"), frame.attrs.get("dividend_yield"))
    greeks.add_columns(frame)
    wings = {}
    for side, prefix in (("call", "CE"), ("put", "PE")):
        strikes = frame["Strike Price"]
        mask = strikes > info["spot"] if side == "call" else strikes < info["spot"]
        selected = greeks.select(frame[mask], prefix, target_delta, tolerance)
        price = selected["strike"]
        value = frame.loc[strikes == price, prefix + " IV"].iloc[0]
        wings[side] = dict(strike=price, delta=selected["delta"], iv=float(value))
    call, put = wings["call"]["iv"], wings["put"]["iv"]
    frame["CE vs ATM"] = frame["CE IV"] - info["atm_iv"]
    frame["PE vs ATM"] = frame["PE IV"] - info["atm_iv"]
    return dict(info, **wings, target_delta=target_delta, risk_reversal=call - put,
                put_call_skew=put - call, butterfly=(call + put) / 2 - info["atm_iv"],
                strikes=frame)


def validate_span(seconds):
    if volatility.number(seconds, "snapshot span") < 0:
        raise ValidationError("Use a nonnegative snapshot span.")


def expiry_list(expiries):
    if not isinstance(expiries, (list, tuple)) or len(expiries) < 2:
        raise ValidationError("Supply at least two expiry indices or dates.")
    result = []
    for value in expiries:
        if isinstance(value, str):
            try:
                value = date.fromisoformat(value)
            except ValueError:
                raise ValidationError("Use ISO expiry dates.") from None
        if type(value) is not date and (type(value) is not int or value < 0):
            raise ValidationError("Use a nonnegative expiry index or date.")
        result.append(value)
    if len(set(result)) != len(result):
        raise ValidationError("Supply distinct expiries.")
    return result


def term_structure(chains, max_snapshot_seconds):
    import pandas as pd

    validate_span(max_snapshot_seconds)
    if not isinstance(chains, (list, tuple)) or len(chains) < 2:
        raise ValidationError("Supply at least two IV chains.")
    rows = [_snapshot(chain)[0] for chain in chains]
    code = rows[0]["stock_code"]
    if (not isinstance(code, str) or not code.strip() or any(row["stock_code"] != code for row in rows)
            or len({chain.attrs["is_index"] for chain in chains}) != 1):
        raise ValidationError("Use chains for the same underlying and exchange.")
    rows.sort(key=lambda row: row["expiry"])
    if len({r["expiry"] for r in rows}) != len(rows):
        raise ValidationError("Each chain must have a different expiry.")
    stamps = [r["as_of"] for r in rows]
    span = (max(stamps) - min(stamps)).total_seconds()
    if span > max_snapshot_seconds:
        raise ValidationError("IV snapshots exceed max_snapshot_seconds.")
    changes = [b["atm_iv"] - a["atm_iv"] for a, b in zip(rows, rows[1:])]
    signs = {1 if x > 0 else -1 for x in changes if not isclose(x, 0, abs_tol=1e-12)}
    if not signs:
        shape = "FLAT"
    elif len(signs) == 2:
        shape = "MIXED"
    else:
        shape = "RISING" if 1 in signs else "FALLING"
    curve = pd.DataFrame(rows)
    curve["change_iv"] = curve["atm_iv"].diff()
    return dict(stock_code=code, shape=shape, snapshot_seconds=span, curve=curve,
                far_minus_near_iv=rows[-1]["atm_iv"] - rows[0]["atm_iv"])
