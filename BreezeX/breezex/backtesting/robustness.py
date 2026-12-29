"""Trade-close simulations from executed backtests or held-out fold results."""
from collections.abc import Mapping
from decimal import Decimal
from random import Random

from ..charges import _amount
from ..exceptions import ValidationError
from .reports import _log, _validate

_ZERO = Decimal(0)


def _sample(source):
    frames = [source]
    if isinstance(source, Mapping):
        folds = source.get("results")
        if not isinstance(folds, Mapping) or not folds or any(type(i) is not int for i in folds):
            raise ValidationError("Supply a walk-forward result with tested folds.")
        frames = [folds[i] for i in sorted(folds)]
    capital = previous = None
    sample = []
    for frame in frames:
        _validate(frame)
        initial = frame.attrs["capital"]["initial_capital"]
        if previous is not None and (frame.timestamp.iat[0] < previous or initial != capital):
            raise ValidationError("Use chronological, non-overlapping folds with equal starting capital.")
        previous, capital = frame.candle_end.iat[-1], initial
        groups = {}
        for row in _log(frame).itertuples(index=False):
            if row.status == "CLOSED":
                pnl, fees, slip = groups.get(row.trade_id, (_ZERO, _ZERO, _ZERO))
                groups[row.trade_id] = (pnl + row.net_pnl, fees + row.total_charges, slip + row.slippage_cost)
        sample.extend(groups.values())
    if not sample:
        raise ValidationError("At least one closed trade is required.")
    return capital, sample


def _path(outcomes, capital):
    peak = minimum = capital
    pnl = depth = pct = _ZERO
    streak = longest = 0
    for change in outcomes:
        pnl += change
        equity = capital + pnl
        peak = max(peak, equity)
        minimum = min(minimum, equity)
        depth = max(depth, peak - equity)
        pct = max(pct, (peak - equity) * 100 / peak)
        streak = streak + 1 if change < 0 else 0
        longest = max(longest, streak)
    return dict(net_pnl=pnl, closing_equity=capital + pnl, return_pct=pnl * 100 / capital,
                max_drawdown=depth, max_drawdown_pct=pct, minimum_equity=minimum,
                max_consecutive_losses=longest)


def _draw(rng, values, method, block_size):
    n = len(values)
    if method == "shuffle":
        return rng.sample(values, n)
    if block_size == 1:
        return rng.choices(values, k=n)
    # Circular blocks keep the first and last trades equally likely.
    drawn = []
    while len(drawn) < n:
        start = rng.randrange(n)
        drawn.extend(values[(start + j) % n] for j in range(min(block_size, n - len(drawn))))
    return drawn


class Robustness:
    @staticmethod
    def monte_carlo(result, *, simulations=1000, seed=None, method="bootstrap",
                    block_size=1, drawdown_limit_pct=20):
        """Resample fixed net INR outcomes. Each path has the original number of trades."""
        import pandas as pd
        if type(simulations) is not int or simulations < 1 or (seed is not None and type(seed) is not int):
            raise ValidationError("Use a positive integer simulation count and an optional integer seed.")
        if method not in ("bootstrap", "shuffle"):
            raise ValidationError("Use bootstrap or shuffle.")
        limit = _amount(drawdown_limit_pct, "drawdown_limit_pct", positive=True, percent=True)
        capital, trades = _sample(result)
        n = len(trades)
        if (type(block_size) is not int or not 1 <= block_size <= n
                or (method == "shuffle" and block_size != 1)):
            raise ValidationError("Use blocks of 1 to the trade count for bootstrap, or 1 for shuffle.")
        rng = Random(seed)
        values = [trade[0] for trade in trades]
        rows = []
        losses = breaches = depleted = 0
        for _ in range(simulations):
            path = _path(_draw(rng, values, method, block_size), capital)
            losses += path["net_pnl"] < 0
            breaches += path["max_drawdown_pct"] >= limit
            depleted += path["minimum_equity"] <= 0
            rows.append(path)
        runs = pd.DataFrame(rows)
        runs.index = pd.RangeIndex(1, simulations + 1, name="simulation")
        percentiles = runs.astype(float).quantile([.05, .25, .5, .75, .95])
        percentiles.index = pd.Index([5, 25, 50, 75, 95], name="percentile")
        summary = dict(method=method, seed=seed, simulations=simulations, block_size=block_size,
                       closed_trades=n, initial_capital=capital, drawdown_limit_pct=limit,
                       probability_of_loss_pct=100 * losses / simulations,
                       probability_of_ruin_pct=100 * depleted / simulations,
                       probability_of_drawdown_pct=100 * breaches / simulations)
        return dict(summary=summary, baseline=_path(values, capital), simulations=runs,
                    percentiles=percentiles)

    @staticmethod
    def stress_test(result, *, cost_multiplier=2, remove_best=1):
        """Compare fixed-fill cost shocks and missed winning trades against historical order."""
        import pandas as pd
        factor = _amount(cost_multiplier, "cost_multiplier")
        if factor < 1 or type(remove_best) is not int or remove_best < 0:
            raise ValidationError("Use cost_multiplier >= 1 and a nonnegative integer remove_best.")
        capital, trades = _sample(result)
        winners = [i for i, trade in enumerate(trades) if trade[0] > 0]
        missed = set(sorted(winners, key=lambda i: trades[i][0], reverse=True)[:remove_best])
        rows = []
        for name, fees, slip, omit in (
                ("baseline", 1, 1, False), ("higher_charges", factor, 1, False),
                ("higher_slippage", 1, factor, False), ("higher_costs", factor, factor, False),
                ("missed_winners", 1, 1, True), ("combined", factor, factor, True)):
            values = [pnl - (fees - 1) * charges - (slip - 1) * slippage
                      for i, (pnl, charges, slippage) in enumerate(trades) if not omit or i not in missed]
            rows.append(dict(scenario=name, closed_trades=len(values), charges_multiplier=fees,
                             slippage_multiplier=slip, **_path(values, capital)))
        return pd.DataFrame(rows).set_index("scenario")
