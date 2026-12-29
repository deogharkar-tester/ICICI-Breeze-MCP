"""Side-by-side comparisons and fixed-allocation portfolio simulations."""
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import asdict
from decimal import Decimal, ROUND_DOWN

from ..charges import _amount
from ..exceptions import ValidationError
from .optimization import _MINIMIZE, _OBJECTIVES
from .parallel import ordered_jobs
from .reports import _validate


def _names(mapping):
    if (not isinstance(mapping, Mapping) or len(mapping) < 2
            or any(not isinstance(k, str) or not k.strip() for k in mapping)):
        raise ValidationError("Supply at least two named strategies.")


def _aligned(results):
    _names(results)
    intervals = None
    for frame in results.values():
        _validate(frame)
        times = frame[["timestamp", "candle_end"]].reset_index(drop=True)
        if intervals is not None and not intervals.equals(times):
            raise ValidationError("Use identical candle intervals for every strategy.")
        intervals = times


def _budgets(names, initial, allocations):
    if allocations is None:
        share = (initial / len(names)).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        budgets = dict.fromkeys(names, share)
        budgets[next(reversed(budgets))] += initial - sum(budgets.values())
        return budgets
    if not isinstance(allocations, Mapping) or set(allocations) != set(names):
        raise ValidationError("Supply one percentage for each strategy.")
    weights = {k: _amount(allocations[k], "allocation", positive=True, percent=True) for k in names}
    if sum(weights.values()) > 100:
        raise ValidationError("Portfolio allocations cannot exceed 100 percent.")
    return {k: (initial * v / 100).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
            for k, v in weights.items()}


def _prepare_member(spec, budget):
    from .engine import BacktestEngine
    if isinstance(spec, BacktestEngine):
        spec = {"engine": spec}
    if (not isinstance(spec, Mapping) or not isinstance(spec.get("engine"), BacktestEngine)
            or set(spec) - {"engine", "quantity", "multileg"}):
        raise ValidationError("Supply a BacktestEngine or engine with quantity or multileg options.")
    source = spec["engine"]
    with source._lock:
        config = asdict(source._config)
        config["initial_capital"] = budget
        trial = BacktestEngine(**config)
        trial._strategy, trial._contract = source._strategy, source._contract
        trial._exits, trial._sizing = source._exits, source._sizing
        trial._schedules, trial._session_rules = source._schedules.copy(), source._session_rules
        trial._data = source._data.copy() if source._data is not None else None
    if "multileg" in spec:
        opts = spec["multileg"]
        if not isinstance(opts, Mapping) or "legs" not in opts or "quantity" in spec:
            raise ValidationError("Supply basket arguments including legs and omit quantity.")
        return trial, (deepcopy(opts), None)
    return trial, (None, spec.get("quantity"))


def _replay(trial, opts, quantity):
    if opts is not None:
        return trial.run_multileg_backtest(**opts)
    return trial.run_backtest(execute_orders=True, quantity=quantity)


def _combine(results, reports, initial, budgets):
    first = next(iter(results.values()))
    combined = first[["timestamp", "candle_end"]].copy().reset_index(drop=True)
    combined.attrs.clear()
    for key in ("GROSS_PNL", "TOTAL_CHARGES", "MARGIN_USED"):
        combined[key] = sum(frame[key].reset_index(drop=True) for frame in results.values())
    combined["NET_PNL"] = combined.GROSS_PNL - combined.TOTAL_CHARGES
    combined["BALANCE"] = combined.NET_PNL + initial
    combined["AVAILABLE_CAPITAL"] = combined.BALANCE - combined.MARGIN_USED
    combined["UNREALIZED_PNL"] = sum(r["equity"].unrealized_pnl for r in reports.values())
    combined["EQUITY"] = combined.BALANCE + combined.UNREALIZED_PNL
    costs = {k: sum(r["costs"][k] for r in reports.values()) for k in first.attrs["costs"]}
    orders, fills, marks = [], [], {}
    for index, (name, frame) in enumerate(results.items(), 1):
        prefix = f"S{index}-"
        for key, records in (("orders", orders), ("trades", fills)):
            for item in frame.attrs[key]:
                row = dict(item, member=name, order_id=prefix + item["order_id"])
                if "basket_id" in item:
                    row["basket_id"] = prefix + str(item["basket_id"])
                records.append(row)
        for trade in reports[name]["trade_log"].itertuples(index=False):
            if trade.status == "OPEN":
                marks[prefix + trade.entry_order_id] = trade.mark_price
    orders.sort(key=lambda o: o["submitted_at"])
    fills.sort(key=lambda o: o["filled_at"])
    final = combined.iloc[-1]
    balance, margin = final.BALANCE, final.MARGIN_USED
    capital = dict(initial_capital=initial, balance=balance, equity=final.EQUITY,
                   available_capital=balance - margin, margin_used=margin,
                   margin_utilization=margin * 100 / balance if balance > 0 else None)
    combined.attrs.update(strategy="Portfolio", mode="PORTFOLIO", bars=len(combined), costs=costs,
                          capital=capital, trades=fills, orders=orders, open_marks=marks,
                          allocations=budgets, idle_cash=initial - sum(budgets.values()))
    return combined


def _rank(reports, objective, maximize):
    import pandas as pd
    if not isinstance(objective, str) or objective not in _OBJECTIVES:
        raise ValidationError("Use a supported grid search objective.")
    if maximize is None:
        maximize = objective not in _MINIMIZE
    if type(maximize) is not bool:
        raise ValidationError("Use a boolean maximize setting.")
    table = pd.DataFrame([dict(member=name, **r["summary"]) for name, r in reports.items()])
    table = table.set_index("member").sort_values(objective, ascending=not maximize, kind="stable")
    table.insert(0, "rank", pd.array([i if valid else None for i, valid in
                                     enumerate(table[objective].notna(), 1)], dtype="Int64"))
    return table


class PortfolioBacktests:
    @classmethod
    def compare_strategies(cls, results, *, objective="return_pct", maximize=None,
                           sessions_per_year=252, risk_free_pct=0):
        """Rank complete, aligned executed results. Undefined scores remain unranked."""
        _aligned(results)
        reports = {name: cls.get_backtest_report(frame, sessions_per_year=sessions_per_year,
                                                  risk_free_pct=risk_free_pct)
                   for name, frame in results.items()}
        return _rank(reports, objective, maximize)

    def run_portfolio_backtest(self, strategies, *, allocations=None, objective="return_pct",
                               maximize=None, sessions_per_year=252, risk_free_pct=0,
                               workers=1, backend="thread"):
        """Run independently funded strategies and combine their marked P&L at each close."""
        import pandas as pd
        _names(strategies)
        initial = self.get_backtest_config()["initial_capital"]
        budgets = _budgets(strategies, initial, allocations)
        jobs = ((name, *_prepare_member(spec, budgets[name])) for name, spec in strategies.items())
        results = {name: result for name, _, result in ordered_jobs(_replay, jobs, workers, backend)}
        _aligned(results)
        reports = {name: self.get_backtest_report(frame, sessions_per_year=sessions_per_year,
                                                  risk_free_pct=risk_free_pct)
                   for name, frame in results.items()}
        comparison = _rank(reports, objective, maximize)
        comparison["contribution_pct"] = comparison.mtm_pnl * 100 / initial
        daily = pd.DataFrame({name: report["daily"].return_pct.astype(float)
                              for name, report in reports.items()})
        combined = _combine(results, reports, initial, budgets)
        summary = self.get_performance_metrics(combined, sessions_per_year=sessions_per_year,
                                               risk_free_pct=risk_free_pct)
        return dict(result=combined, summary=summary, results=results, comparison=comparison,
                    correlation=daily.corr())
