"""Risk-neutral terminal probabilities for a piecewise-linear expiry payoff."""
from decimal import Decimal, localcontext
from math import fsum, inf, isfinite, log, sqrt

from . import option_payoff, option_selection, trading_calendar, volatility
from .exceptions import ValidationError


def _ranges(payoff):
    """Split each linear segment at its zero, preserving entire flat zero intervals."""
    points = payoff["payoff_points"]
    ranges = {"profit": [], "loss": [], "flat": []}

    def add(start, end, sign, *, merge=True):
        intervals = ranges["profit" if sign > 0 else "loss" if sign < 0 else "flat"]
        if merge and intervals and intervals[-1][1] == start:
            intervals[-1] = (intervals[-1][0], end)
        else:
            intervals.append((start, end))

    for i, point in enumerate(points):
        start, pnl = point["spot"], point["pnl"]
        if i + 1 < len(points):
            following = points[i + 1]
            end = following["spot"]
            slope = (following["pnl"] - pnl) / (end - start)
        else:
            end, slope = Decimal("Infinity"), payoff["tail_slope"]
        if pnl and slope and (pnl < 0) != (slope < 0):
            root = start - pnl / slope
            if start < root < end:
                add(start, root, pnl)
                add(root, end, slope)
                continue
        add(start, end, pnl or slope, merge=bool(pnl) or not slope)
    return ranges


def estimate(plan, client, iv, spot_price, premiums, deltas, total_costs, as_of):
    sigma = volatility.number(iv, "IV", True)
    rate, dividend = plan.config.risk_free_rate, plan.config.dividend_yield
    if rate is None:
        raise ValidationError("Supply risk_free_rate as an annual decimal for probability of profit.")
    stamp = trading_calendar._local(as_of)
    spot = option_selection._spot(plan, client, spot_price, True)
    payoff = option_payoff.summarize(plan, client, spot_price=spot, premiums=premiums,
                                     deltas=deltas, total_costs=total_costs, as_of=stamp)
    start, end, years = volatility.timing(payoff["expiry"], stamp, plan.config.exchange == "INDEX")
    drift = (rate - dividend - sigma * sigma / 2) * years
    width = sigma * sqrt(years)
    if not isfinite(drift) or not isfinite(width) or width <= 0:
        raise ValidationError("Probability inputs exceed numeric range.")

    def z(price):
        if not price:
            return -inf
        if price.is_infinite():
            return inf
        return (log(price / spot) - drift) / width

    def mass(low, high):
        a, b = z(low), z(high)
        # Use survival probabilities in the upper tail to avoid subtracting two near-ones.
        if a >= 0:
            return volatility.cdf(-a) - volatility.cdf(-b)
        return volatility.cdf(b) - volatility.cdf(a)

    with localcontext() as ctx:
        ctx.prec = 40
        ranges = _ranges(payoff)
        probabilities = {key: min(1.0, fsum(mass(a, b) for a, b in intervals))
                         for key, intervals in ranges.items()}
    return dict(name=plan.name, symbol=plan.symbol, model="RISK_NEUTRAL_LOGNORMAL",
                probability_of_profit=probabilities["profit"], pop_percent=100 * probabilities["profit"],
                probability_of_loss=probabilities["loss"], probability_of_breakeven=probabilities["flat"],
                profit_ranges=ranges["profit"], breakevens=payoff["breakevens"],
                spot_price=spot, iv=sigma, risk_free_rate=rate, dividend_yield=dividend,
                as_of=start, expiry=payoff["expiry"], expiry_time=end, total_costs=payoff["total_costs"])
