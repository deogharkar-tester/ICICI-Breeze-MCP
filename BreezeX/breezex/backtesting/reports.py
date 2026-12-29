"""Reports built from a complete executed backtest, independent of engine state."""
from decimal import Decimal
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from ..charges import _COMPONENTS
from ..exceptions import ValidationError
from .performance import performance

_ZERO = Decimal(0)
_LOG = ("trade_id", "basket_id", "leg", "symbol", "instrument", "expiry", "strike",
        "direction", "quantity", "status", "entry_order_id", "entry_time", "entry_price",
        "exit_order_id", "exit_time", "exit_price", "exit_reason", "duration", "mark_price",
        "gross_pnl", "unrealized_pnl", "total_charges", "slippage_cost", "net_pnl", "mtm_pnl")
_ORDERS = ("order_id", "basket_id", "leg", "transaction_type", "quantity", "submitted_at",
           "status", "rejection_reason", "filled_at", "execution_price", "exit_reason")
_FILLS = ("order_id", "basket_id", "leg", "transaction_type", "quantity", "filled_at",
          "fill_phase", "reference_price", "execution_price", "turnover", *_COMPONENTS,
          "total_charges", "slippage_cost", "exit_reason")


def _validate(result):
    import pandas as pd
    if (not isinstance(result, pd.DataFrame) or result.empty
            or result.attrs.get("bars") != len(result)
            or not {"trades", "orders", "capital", "costs", "mode", "strategy"} <= result.attrs.keys()
            or not {"candle_end", "BALANCE", "NET_PNL", "MARGIN_USED", "TOTAL_CHARGES"} <= set(result)
            or not result.candle_end.is_monotonic_increasing or not result.candle_end.is_unique
            or result.NET_PNL.iat[-1] != result.attrs["costs"]["net_pnl"]):
        raise ValidationError("Use the complete result of an executed backtest.")


def _records(rows, columns):
    import pandas as pd
    extras = list(dict.fromkeys(k for row in rows for k in row if k not in columns))
    return pd.DataFrame.from_records(rows, columns=[*columns, *extras])


def _log(result):
    # Automatic execution has one full entry and at most one full exit per leg.
    active, rows = {}, []
    for fill in result.attrs["trades"]:
        leg = (fill.get("member"), fill.get("leg"))
        if leg not in active:
            row = {key: fill.get(key) for key in _LOG}
            row.update(trade_id=fill.get("basket_id", len(rows) + 1), status="OPEN",
                       entry_order_id=fill["order_id"], entry_time=fill["filled_at"],
                       entry_price=fill["execution_price"],
                       direction="LONG" if fill["transaction_type"] == "BUY" else "SHORT")
            if "member" in fill:
                row["member"] = fill["member"]
                row["trade_id"] = fill.get("basket_id", fill["order_id"])
            active[leg] = row
            rows.append(row)
        else:
            row = active.pop(leg)
            row.update(status="CLOSED", exit_order_id=fill["order_id"], exit_time=fill["filled_at"],
                       exit_price=fill["execution_price"], exit_reason=fill.get("exit_reason", "SIGNAL"))
            for key in ("total_charges", "slippage_cost"):
                row[key] += fill[key]
    for row in rows:
        closed = row["status"] == "CLOSED"
        end = row["exit_time"] if closed else result.candle_end.iat[-1]
        row["duration"] = end - row["entry_time"]
        column = row["leg"] + "_close" if row["leg"] else "close"
        if closed:
            mark = row["exit_price"]
        elif "member" in row:
            mark = result.attrs["open_marks"][row["entry_order_id"]]
        else:
            mark = Decimal(str(result[column].iat[-1]))
        row["mark_price"] = mark
        signed = row["quantity"] * (1 if row["direction"] == "LONG" else -1)
        pnl = (mark - row["entry_price"]) * signed
        row["gross_pnl"] = pnl if closed else _ZERO
        row["unrealized_pnl"] = _ZERO if closed else pnl
        row["net_pnl"] = row["gross_pnl"] - row["total_charges"]
        row["mtm_pnl"] = pnl - row["total_charges"]
    if "allocations" in result.attrs:
        # Overlapping positions realize in exit order, which drives streaks and stress paths.
        rows.sort(key=lambda row: (row["status"] == "OPEN", row["exit_time"] or row["entry_time"]))
    return _records(rows, _LOG)


def _equity(result, initial):
    import pandas as pd
    if "contracts" in result.attrs or "allocations" in result.attrs:
        marks = result.UNREALIZED_PNL
    else:
        marks = [(Decimal(str(price)) - avg) * qty if qty else _ZERO
                 for price, avg, qty in zip(result.close, result.AVG_PRICE, result.POSITION_QTY)]
    peak = initial
    rows, daily = [], []
    prior, fees, realized = initial, _ZERO, _ZERO
    for end, balance, margin, cost, gross, mark in zip(
            result.candle_end, result.BALANCE, result.MARGIN_USED, result.TOTAL_CHARGES,
            result.GROSS_PNL, marks):
        equity = balance + mark
        peak = max(peak, equity)
        rows.append(dict(candle_end=end, balance=balance, unrealized_pnl=mark, equity=equity,
                         margin_used=margin, drawdown=peak - equity,
                         drawdown_pct=(peak - equity) * 100 / peak))
        if not daily or daily[-1]["date"] != end.date():
            daily.append(dict(date=end.date(), opening_equity=prior, gross_pnl=_ZERO,
                              total_charges=_ZERO))
        day = daily[-1]
        day["total_charges"] += cost - fees
        day["gross_pnl"] += gross - realized
        day.update(closing_equity=equity, equity_change=equity - day["opening_equity"],
                   net_pnl=day["gross_pnl"] - day["total_charges"], unrealized_pnl=mark)
        prior, fees, realized = equity, cost, gross
    return pd.DataFrame(rows), pd.DataFrame(daily)


class BacktestReports:
    @staticmethod
    def get_trade_log(result):
        """Return one row per entered position or basket leg, including open exposure."""
        _validate(result)
        return _log(result)

    @staticmethod
    def get_backtest_report(result, *, sessions_per_year=252, risk_free_pct=0):
        """Return fresh report tables and a strategy-level summary."""
        return BacktestReports._report(result, sessions_per_year, risk_free_pct, False)

    @staticmethod
    def _report(result, sessions_per_year, risk_free_pct, summary_only):
        _validate(result)
        meta = result.attrs
        initial = meta["capital"]["initial_capital"]
        log = _log(result)
        equity, daily = _equity(result, initial)
        groups = {}
        for row in log.itertuples(index=False):
            trade = groups.setdefault(row.trade_id, dict(trade_id=row.trade_id, status=row.status,
                                      entry_time=row.entry_time, exit_time=row.exit_time,
                                      exit_reason=row.exit_reason, legs=0, net_pnl=_ZERO, mtm_pnl=_ZERO))
            if hasattr(row, "member"):
                trade["member"] = row.member
            trade["legs"] += 1
            trade["net_pnl"] += row.net_pnl
            trade["mtm_pnl"] += row.mtm_pnl
        closed = [t["net_pnl"] for t in groups.values() if t["status"] == "CLOSED"]
        count = len(closed)
        wins = sum(x > 0 for x in closed)
        losses = sum(x < 0 for x in closed)
        final = equity.equity.iat[-1]
        costs = meta["costs"].copy()
        summary = dict(strategy=meta["strategy"], mode=meta["mode"], bars=len(result),
                       start=result.timestamp.iat[0], end=result.candle_end.iat[-1],
                       initial_capital=initial, closing_balance=result.BALANCE.iat[-1],
                       closing_equity=final, return_pct=(final - initial) * 100 / initial,
                       gross_pnl=costs["gross_pnl"], total_charges=costs["total_charges"],
                       slippage_cost=costs["slippage_cost"], net_pnl=costs["net_pnl"],
                       unrealized_pnl=equity.unrealized_pnl.iat[-1], mtm_pnl=final - initial,
                       max_drawdown=equity.drawdown.max(), max_drawdown_pct=equity.drawdown_pct.max(),
                       peak_margin=equity.margin_used.max(), fills=len(meta["trades"]),
                       rejected_orders=sum(o["status"] == "REJECTED" for o in meta["orders"]),
                       closed_trades=count, open_trades=len(groups) - count,
                       wins=wins, losses=losses, breakeven=count - wins - losses,
                       win_rate_pct=Decimal(100 * wins) / count if count else None,
                       best_trade=max(closed, default=None), worst_trade=min(closed, default=None),
                       average_trade=sum(closed) / count if count else None)
        summary.update(performance(summary, closed, equity, daily, sessions_per_year, risk_free_pct))
        if summary_only:
            return summary
        trades = _records(list(groups.values()), ("trade_id", "status", "entry_time", "exit_time",
                                                  "exit_reason", "legs", "net_pnl", "mtm_pnl"))
        return dict(summary=summary, costs=costs, trades=trades, trade_log=log,
                    orders=_records(meta["orders"], _ORDERS), fills=_records(meta["trades"], _FILLS),
                    equity=equity, daily=daily)

    @classmethod
    def get_performance_metrics(cls, result, *, sessions_per_year=252, risk_free_pct=0):
        """Return the full summary, including trade, return and drawdown metrics."""
        return cls._report(result, sessions_per_year, risk_free_pct, True)

    @classmethod
    def export_backtest_report(cls, result, path, *, sessions_per_year=252, risk_free_pct=0):
        """Write one CSV per report section to a new ZIP archive."""
        import pandas as pd
        report = cls.get_backtest_report(result, sessions_per_year=sessions_per_year,
                                         risk_free_pct=risk_free_pct)
        path = Path(path)
        with ZipFile(path, "x", compression=ZIP_DEFLATED) as archive:
            for name, section in report.items():
                table = pd.DataFrame([section]) if isinstance(section, dict) else section
                archive.writestr(name + ".csv", table.to_csv(index=False))
        return path

    @classmethod
    def plot_backtest(cls, result, *, title="Strategy performance"):
        """Return a self-contained HTML dashboard for an executed result."""
        from .charts import dashboard
        return dashboard(cls.get_backtest_report(result), title)

    @classmethod
    def export_backtest_chart(cls, result, path, *, title="Strategy performance"):
        """Write an offline dashboard to a new HTML file."""
        page = cls.plot_backtest(result, title=title)
        path = Path(path)
        with path.open("x", encoding="utf-8") as stream:
            stream.write(page)
        return path
