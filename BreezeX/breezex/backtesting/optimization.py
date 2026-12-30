"""Deterministic parameter search using isolated executed backtests."""
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import asdict, replace
from itertools import product

from ..exceptions import ValidationError
from .parallel import ordered_jobs
from .strategy import _definition

_MINIMIZE = {"max_drawdown", "max_drawdown_pct", "max_underwater_bars", "annualized_volatility_pct",
             "historical_var_95_pct", "historical_cvar_95_pct", "max_consecutive_losses",
             "total_charges", "peak_margin", "average_loss"}
_OBJECTIVES = _MINIMIZE | {"net_pnl", "mtm_pnl", "return_pct", "closing_equity", "win_rate_pct",
                           "sharpe_ratio", "sortino_ratio", "calmar_ratio", "profit_factor",
                           "payoff_ratio", "expectancy", "annualized_return_pct", "recovery_factor",
                           "average_trade", "worst_trade"}


def _grid(grid, limit):
    if not isinstance(grid, Mapping) or not grid:
        raise ValidationError("Supply a nonempty parameter grid.")
    if type(limit) is not int or limit < 1:
        raise ValidationError("max_runs must be a positive integer.")
    size = 1
    for key, values in grid.items():
        if not isinstance(key, str) or not key.isidentifier():
            raise ValidationError("Use Python identifiers for parameter names.")
        if not isinstance(values, (list, tuple, range)) or not values:
            raise ValidationError("Each parameter requires a nonempty list, tuple or range.")
        size *= len(values)
        if size > limit:
            raise ValidationError("Grid exceeds max_runs before constraints.")
    keys = tuple(grid)
    return (dict(zip(keys, values)) for values in product(*deepcopy(tuple(grid.values()))))


def _parameterize(strategy, params):
    if strategy and strategy.callback is not None:
        return _definition(strategy.name, strategy.callback, strategy.indicators,
                           {**strategy.parameters, **params})
    if strategy and strategy.name.upper() == "EMA_CROSSOVER":
        fast, slow = strategy.indicators["ema"]
        return _definition(strategy.name, None, None, {"fast_ema": fast, "slow_ema": slow, **params})
    raise ValidationError("Register EMA_CROSSOVER or a strategy callback, or supply configure.")


def _execute(trial, quantity, multileg, window):
    if window:
        trial._session_rules = replace(trial._session_rules, settle_at_end=True)
    result = (trial.run_backtest(execute_orders=True, quantity=quantity) if multileg is None
              else trial.run_multileg_backtest(**multileg))
    if window:
        result = result.loc[~result.is_warmup].reset_index(drop=True)
        result.attrs["bars"] = len(result)
    return result


def _evaluate(trial, quantity, multileg, window, sessions_per_year, risk_free_pct):
    result = _execute(trial, quantity, multileg, window)
    metrics = trial.get_performance_metrics(result, sessions_per_year=sessions_per_year,
                                            risk_free_pct=risk_free_pct)
    return metrics, None if window else result


def _evaluate_options(trial, plan, candles, settings, sessions_per_year, risk_free_pct):
    result = trial.run_option_strategy_backtest(plan, candles, **settings)
    metrics = trial.get_performance_metrics(result, sessions_per_year=sessions_per_year,
                                            risk_free_pct=risk_free_pct)
    return metrics, result


class Optimization:
    def optimize_option_strategy(self, plan, candles, param_grid, *, lot_size, objective="return_pct",
                                 maximize=None, min_trades=1, max_runs=1000, constraint=None,
                                 sessions_per_year=252, risk_free_pct=0, workers=1, backend="thread",
                                 **settings):
        """Rank historical basket exits and quantity multiples on identical option data."""
        if not isinstance(param_grid, Mapping) or set(param_grid) - {"stop_loss", "target", "lots_multiplier"}:
            raise ValidationError("Choose stop_loss, target and/or lots_multiplier for the options grid.")
        if set(settings).intersection(param_grid):
            raise ValidationError("Specify each setting either as fixed or in the grid.")
        inputs = (plan, deepcopy(candles), dict(settings, lot_size=lot_size))
        return self._search(param_grid, objective=objective, maximize=maximize, min_trades=min_trades,
                            max_runs=max_runs, constraint=constraint, configure=None, quantity=None,
                            multileg=None, sessions_per_year=sessions_per_year, risk_free_pct=risk_free_pct,
                            window=False, workers=workers, backend=backend, option_inputs=inputs)

    def grid_search(self, param_grid, *, objective="return_pct", maximize=None, min_trades=1,
                    max_runs=1000, constraint=None, configure=None, quantity=None, multileg=None,
                    sessions_per_year=252, risk_free_pct=0, workers=1, backend="thread"):
        """Evaluate a Cartesian grid. Hooks receive constraint(params) and configure(trial, params)."""
        return self._search(param_grid, objective=objective, maximize=maximize, min_trades=min_trades,
                            max_runs=max_runs, constraint=constraint, configure=configure, quantity=quantity,
                            multileg=multileg, sessions_per_year=sessions_per_year, risk_free_pct=risk_free_pct,
                            window=False, workers=workers, backend=backend)

    def _search(self, param_grid, *, objective, maximize, min_trades, max_runs, constraint, configure,
                quantity, multileg, sessions_per_year, risk_free_pct, window, workers, backend, option_inputs=None):
        import pandas as pd
        from .engine import BacktestEngine
        candidates = _grid(param_grid, max_runs)
        if not isinstance(objective, str) or objective not in _OBJECTIVES:
            raise ValidationError("Unknown objective. Choose from " + ", ".join(sorted(_OBJECTIVES)))
        if maximize is None:
            maximize = objective not in _MINIMIZE
        if type(maximize) is not bool or type(min_trades) is not int or min_trades < 0:
            raise ValidationError("Use boolean maximize and a nonnegative integer min_trades.")
        if any(hook is not None and not callable(hook) for hook in (constraint, configure)):
            raise ValidationError("Use callable constraint and configure hooks.")
        if multileg is not None:
            if not isinstance(multileg, Mapping) or "legs" not in multileg or quantity is not None:
                raise ValidationError("Supply multileg options including legs and omit quantity.")
            multileg = deepcopy(dict(multileg))
        with self._lock:
            config = asdict(self._config)
            data = self._data.copy() if self._data is not None else None
            strategy, contract = self._strategy, self._contract
            exits, sizing = self._exits, self._sizing
            schedules, session = self._schedules.copy(), self._session_rules
        rows, eligible = [], []
        best = best_metrics = best_result = winner = None

        def jobs():
            for index, params in enumerate(candidates, 1):
                row = dict(trial=index, params=params, status="FILTERED", score=None, rank=None)
                if not window:
                    rows.append(row)
                if constraint is not None:
                    keep = constraint(deepcopy(params))
                    if type(keep) is not bool:
                        raise ValidationError("constraint must return a boolean.")
                    if not keep:
                        continue
                trial = BacktestEngine(**config)
                trial._data = data.copy() if data is not None else None
                trial._contract, trial._strategy = contract, strategy
                trial._exits, trial._sizing = exits, sizing
                trial._schedules, trial._session_rules = schedules.copy(), session
                if option_inputs is not None:
                    plan, candles, settings = option_inputs
                    options = (plan, candles, {**settings, **params}, sessions_per_year, risk_free_pct)
                    yield row, trial, deepcopy(options) if workers > 1 and backend == "thread" else options
                    continue
                original_data = trial._data
                if configure is None:
                    trial._strategy = _parameterize(strategy, deepcopy(params))
                else:
                    configure(trial, deepcopy(params))
                if window and (trial._config.initial_capital != config["initial_capital"]
                               or trial._data is not original_data):
                    raise ValidationError("Walk-forward configuration must preserve capital and candles.")
                basket = deepcopy(multileg) if workers > 1 and backend == "thread" else multileg
                yield row, trial, (quantity, basket, window, sessions_per_year, risk_free_pct)

        evaluate = _evaluate_options if option_inputs is not None else _evaluate
        for row, trial, (metrics, result) in ordered_jobs(evaluate, jobs(), workers, backend):
            score = metrics[objective]
            row.update(metrics, score=score)
            if metrics["closed_trades"] < min_trades:
                row["status"] = "MIN_TRADES"
            elif score is None:
                row["status"] = "UNDEFINED"
            else:
                row["status"] = "RANKED"
                if not window:
                    eligible.append(row)
                if best is None or (score > best["score"] if maximize else score < best["score"]):
                    best, best_metrics, best_result, winner = row, metrics, result, trial
        if window:
            return winner, best
        eligible.sort(key=lambda r: r["score"], reverse=maximize)
        for rank, row in enumerate(eligible, 1):
            row["rank"] = rank
        trials = pd.DataFrame(eligible + [r for r in rows if r["rank"] is None])
        trials["rank"] = trials["rank"].astype("Int64")
        return dict(objective=objective, maximize=maximize, trials=trials,
                    best_params=deepcopy(best["params"]) if best else None,
                    best_score=best["score"] if best else None, best_metrics=best_metrics,
                    best_result=best_result)

    optimize_strategy = grid_search
