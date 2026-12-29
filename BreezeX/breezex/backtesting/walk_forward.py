"""Chronological parameter selection and independent out-of-sample replays."""
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import asdict
from decimal import Decimal

from ..exceptions import ValidationError
from .optimization import _execute


def _basket(options):
    """Normalize and align the complete series before any positional slicing."""
    from .engine import BacktestEngine
    if not isinstance(options, Mapping) or not isinstance(options.get("legs"), Mapping) or len(options["legs"]) < 2:
        raise ValidationError("Supply multileg options with at least two legs.")
    options = deepcopy(dict(options))
    common = {k: options[k] for k in ("timeframe", "strict", "warmup_bars") if k in options}
    source = BacktestEngine()
    base = None
    if options.get("signal_data") is not None:
        base = options["signal_data"] = source.prepare_backtest_data(options["signal_data"], **common)
    expiry = options.get("expiry") if options.get("is_index") else None
    for leg in options["legs"].values():
        if not isinstance(leg, dict) or "data" not in leg:
            raise ValidationError("Supply a dictionary with data for each leg.")
        frame = source.prepare_backtest_data(leg["data"], exchange="NFO", index_expiry=expiry, **common)
        if base is None:
            base = frame
        if not base[["timestamp", "candle_end"]].equals(frame[["timestamp", "candle_end"]]):
            raise ValidationError("All legs and signals require identical candle intervals.")
        leg["data"] = frame
    return base, options


def _slice(frame, start, end, warmup):
    part = frame.iloc[start-warmup:end].reset_index(drop=True)
    part.attrs = {k: frame.attrs[k] for k in ("replay_session", "contract") if k in frame.attrs}
    part["is_warmup"] = part.index < warmup
    return part


def _window(engine, source, basket, start, end, warmup):
    if basket is None:
        engine._data = _slice(source, start, end, warmup)
        return None
    opts = dict(basket, warmup_bars=warmup)
    opts["legs"] = {name: dict(leg, data=_slice(leg["data"], start, end, warmup))
                    for name, leg in basket["legs"].items()}
    if basket.get("signal_data") is not None:
        opts["signal_data"] = _slice(basket["signal_data"], start, end, warmup)
    return opts


class WalkForward:
    def walk_forward(self, param_grid, *, train_bars, test_bars, step_bars=None, gap_bars=0,
                     expanding=False, warmup_bars=None, objective="return_pct", maximize=None,
                     min_trades=1, max_runs=1000, constraint=None, configure=None, quantity=None,
                     multileg=None, sessions_per_year=252, risk_free_pct=0, workers=1, backend="thread"):
        """Select on each train window, then evaluate the winner on the next unseen window."""
        import pandas as pd
        from .engine import BacktestEngine
        step = test_bars if step_bars is None else step_bars
        if (any(type(v) is not int or v < 1 for v in (train_bars, test_bars, step))
                or step < test_bars or type(expanding) is not bool
                or type(gap_bars) is not int or gap_bars < 0):
            raise ValidationError("Use positive window lengths, non-overlapping tests and a nonnegative gap.")
        with self._lock:
            training = BacktestEngine(**asdict(self._config))
            training._strategy = self._strategy
            training._exits, training._sizing = self._exits, self._sizing
            training._schedules, training._session_rules = self._schedules.copy(), self._session_rules
            if multileg is None:
                if self._data is None:
                    raise ValidationError("Prepare backtest data before walk-forward validation.")
                source = self._data.copy()
                training._contract = self._contract
        if multileg is not None:
            source, multileg = _basket(multileg)
        reserved = int(source.is_warmup.sum())
        warmup = reserved if warmup_bars is None else warmup_bars
        if type(warmup) is not int or warmup < 0:
            raise ValidationError("Use a nonnegative integer warmup_bars.")
        first = max(reserved, warmup)
        stop = len(source) - gap_bars - test_bars
        if first + train_bars > stop:
            raise ValidationError("Insufficient candles for one complete train and test window.")
        rows, results = [], {}
        grid = deepcopy(param_grid)
        for fold, end in enumerate(range(first + train_bars, stop + 1, step), 1):
            start = first if expanding else end - train_bars
            test = end + gap_bars
            last = test + test_bars
            basket = _window(training, source, multileg, start, end, warmup)
            winner, best = training._search(
                grid, objective=objective, maximize=maximize, min_trades=min_trades, max_runs=max_runs,
                constraint=constraint, configure=configure, quantity=quantity, multileg=basket,
                sessions_per_year=sessions_per_year, risk_free_pct=risk_free_pct, window=True,
                workers=workers, backend=backend)
            row = dict(fold=fold, train_start=source.timestamp.iat[start], train_end=source.candle_end.iat[end-1],
                       test_start=source.timestamp.iat[test], test_end=source.candle_end.iat[last-1],
                       train_bars=end-start, test_bars=test_bars, status="NO_WINNER", params=None,
                       train_score=None, test_score=None, net_pnl=None, return_pct=None,
                       max_drawdown_pct=None, closed_trades=None)
            rows.append(row)
            if winner is None:
                continue
            # Transfer the fitted settings only. No configuration hook sees the test frame.
            basket = _window(winner, source, multileg, test, last, warmup)
            result = _execute(winner, quantity, basket, True)
            metrics = winner.get_performance_metrics(result, sessions_per_year=sessions_per_year,
                                                       risk_free_pct=risk_free_pct)
            row.update(status="TESTED", params=best["params"], train_score=best["score"],
                       test_score=metrics[objective], **{key: metrics[key] for key in
                       ("net_pnl", "return_pct", "max_drawdown_pct", "closed_trades")})
            results[fold] = result
        tested = [row for row in rows if row["status"] == "TESTED"]
        pnl = sum((row["net_pnl"] for row in tested), Decimal(0))
        summary = dict(folds=len(rows), tested_folds=len(tested), skipped_folds=len(rows)-len(tested),
                       profitable_folds=sum(row["net_pnl"] > 0 for row in tested),
                       closed_trades=sum(row["closed_trades"] for row in tested),
                       net_pnl=pnl if tested else None, unused_tail_bars=len(source)-last,
                       return_pct=pnl * 100 / training.cash if tested else None)
        return dict(objective=objective, folds=pd.DataFrame(rows), results=results, summary=summary)

    walk_forward_optimization = walk_forward
