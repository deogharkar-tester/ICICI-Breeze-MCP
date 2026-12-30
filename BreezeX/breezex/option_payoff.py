"""Piecewise-linear expiry P&L for single-expiry option baskets."""
from collections import defaultdict
from decimal import Decimal, localcontext

from .exceptions import ValidationError
from .option_capital import _money
from .option_selection import resolve_legs
from .orders import _price

_ZERO = Decimal("0.00")
_INFINITY = Decimal("Infinity")


def _breakevens(points, tail_slope):
    """Collect isolated roots and merge adjacent flat zero-P&L segments."""
    roots = []
    for i, (start, pnl) in enumerate(points):
        if i + 1 == len(points):
            end, slope = _INFINITY, tail_slope
        else:
            end, next_pnl = points[i + 1]
            slope = (next_pnl - pnl) / (end - start)
        if not slope:
            if not pnl:
                if roots and isinstance(roots[-1], tuple) and roots[-1][1] == start:
                    roots[-1] = (roots[-1][0], end)
                else:
                    roots.append((start, end))
            continue
        # Each interval owns its left endpoint. A preceding zero range includes it too.
        if not pnl:
            if not roots or not isinstance(roots[-1], tuple) or roots[-1][1] != start:
                roots.append(start)
        elif (pnl < 0) != (slope < 0):
            root = start - pnl / slope
            if root < end:
                roots.append(root)
    return roots


def summarize(strategy, client, *, spot_price, premiums, deltas, total_costs, as_of=None):
    costs = _money(total_costs, zero=True)
    rows = resolve_legs(strategy, client, spot_price, premiums, deltas, include_prices=True, as_of=as_of)
    expiries = {row["expiry"] for row in rows.values() if row["instrument"] != "EQ"}
    if len(expiries) != 1:
        raise ValidationError("Expiry payoff requires all legs to settle on the same date.")

    with localcontext() as ctx:
        ctx.prec = 40
        premium = intrinsic = _ZERO
        slope = 0
        changes = defaultdict(int)
        for row in rows.values():
            if row["instrument"] == "EQ":
                intrinsic -= row["entry_price"] * row["units"]
                slope += row["units"]
                continue
            price = _price(row["premium"], row["tick_size"], "premium")
            strike, units = row["strike"], row["units"]
            premium -= price * units
            # At zero only puts have intrinsic value. Both sides change slope by
            # their signed number of units at the strike.
            if row["instrument"] == "PE":
                intrinsic += strike * units
                slope -= units
            changes[strike] += units

        points = [(_ZERO, premium + intrinsic - costs)]
        for strike, change in sorted(changes.items()):
            previous, pnl = points[-1]
            points.append((strike, pnl + slope * (strike - previous)))
            slope += change
        values = [pnl for _, pnl in points]
        best = _INFINITY if slope > 0 else max(values)
        worst = -_INFINITY if slope < 0 else min(values)
        report = dict(name=strategy.name, expiry=expiries.pop(), currency="INR", legs=rows,
                      net_premium=premium, total_costs=costs, best_pnl=best, worst_pnl=worst,
                      max_profit=max(_ZERO, best), max_loss=max(_ZERO, -worst),
                      breakevens=_breakevens(points, slope), tail_slope=slope,
                      payoff_points=[dict(spot=spot, pnl=pnl) for spot, pnl in points])
        if strategy.strategy_type == "SYNTHETIC_FUTURES":
            # The signed slope is the exposure in underlying units.
            report["synthetic_entry_price"] = next(iter(changes)) - premium / slope
        return report


def near_expiry(strategy, client, settlement, far_price, premiums, spot_price, total_costs):
    """Mark the remaining option instead of assuming it expires with the near leg."""
    settlement = _money(settlement, zero=True)
    far_price = _money(far_price, zero=True)
    costs = _money(total_costs, zero=True)
    rows = resolve_legs(strategy, client, spot_price, premiums, include_prices=True)
    near = rows["near"]
    difference = settlement - near["strike"]
    intrinsic = max(_ZERO, difference if near["instrument"] == "CE" else -difference)
    pnl = -costs
    for row, mark in ((near, intrinsic), (rows["far"], far_price)):
        entry = _price(row["premium"], row["tick_size"], "premium")
        pnl += (mark - entry) * row["units"]
    return pnl
