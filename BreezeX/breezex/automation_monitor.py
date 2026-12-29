"""Read-only monitoring of strategy dispatch and locally observed execution."""
from collections import Counter
from dataclasses import dataclass, asdict
from datetime import datetime
from html import escape
import os
from pathlib import Path
from time import perf_counter

from . import trading_calendar


@dataclass
class Runtime:
    polls: int = 0
    dispatched: int = 0
    skipped: int = 0
    errors: int = 0
    submitted: int = 0
    fills: int = 0
    blocked: int = 0
    last_error_type: str | None = None
    last_signal: str | None = None
    last_execution: str | None = None
    last_started_at: datetime | None = None
    last_finished_at: datetime | None = None
    last_ms: float | None = None
    max_ms: float | None = None
    total_ms: float = 0
    started: float | None = None

    def begin(self):
        self.polls += 1
        self.last_started_at = datetime.now(trading_calendar.IST)
        self.started = perf_counter()

    def finish(self, outcome, error):
        elapsed = (perf_counter() - self.started) * 1000
        self.started = None
        self.last_finished_at = datetime.now(trading_calendar.IST)
        self.last_ms = elapsed
        self.total_ms += elapsed
        self.max_ms = max(elapsed, self.max_ms or 0)
        if error:
            self.errors += 1
            self.last_error_type = error
        elif outcome is None:
            self.skipped += 1
        else:
            self.dispatched += 1

    def observe(self, row):
        if row.get("trigger") in ("TICK", "CANDLE_CLOSE"):
            self.last_signal = row["signal"]
        if row["event"] == "EXECUTION":
            status = self.last_execution = row["status"]
            self.submitted += status == "SUBMITTED"
            self.fills += status == "FILLED" or bool(row.get("filled_quantity"))
            self.blocked += status == "BLOCKED"

    def snapshot(self, now):
        result = asdict(self)
        start = result.pop("started")
        completed = self.dispatched + self.skipped + self.errors
        result.update(busy=start is not None, active_ms=(now-start)*1000 if start is not None else None,
                      average_ms=self.total_ms/completed if completed else None)
        return result


def _cell(value):
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.2f}"
    return escape(str(value))


def _html(data):
    columns = (("name", "Strategy"), ("symbol", "Instrument"), ("status", "State"), ("mode", "Mode"),
               ("position", "Local position"), ("last_signal", "Signal"), ("last_execution", "Execution"),
               ("fills", "Fills"), ("blocked", "Blocked"), ("reconciliation", "Last check"),
               ("risk_breach", "Risk breach"))
    timings = (("name", "Strategy"),
               ("polls", "Polls"), ("dispatched", "Dispatched"), ("skipped", "Skipped"), ("errors", "Errors"), ("last_error_type", "Last error"),
               ("average_ms", "Avg ms"), ("max_ms", "Max ms"), ("active_ms", "Active ms"),
               ("last_finished_at", "Last completion"))
    def table(fields):
        headings = "".join(f"<th>{label}</th>" for _, label in fields)
        rows = []
        for row in data["strategies"].values():
            values = "".join(f"<td>{_cell(row[field])}</td>" for field, _ in fields)
            rows.append(f"<tr>{values}</tr>")
        return (f"<article><table><thead><tr>{headings}</tr></thead>"
                f"<tbody>{''.join(rows)}</tbody></table></article>")

    cards = "".join(f"<div>{key.replace('_', ' ')}<strong>{value}</strong></div>"
                    for key, value in data["summary"].items())
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>BreezeX | Strategy monitor</title>
<style>
body{{background:#f3f6fa;color:#172e45;font:15px system-ui;margin:4vw}}
h1{{letter-spacing:-1px}}p{{color:#49647b}}section{{display:flex;flex-wrap:wrap;gap:12px;margin:24px 0}}
div,article{{background:white;border:1px solid #dbe4ec;border-radius:10px}}
div{{padding:16px;flex:1;text-transform:capitalize;white-space:nowrap}}
strong{{display:block;color:#006864;font-size:26px}}article{{overflow:auto}}
table{{border-collapse:collapse;width:100%;white-space:nowrap;text-align:left}}
th,td{{padding:14px;border-bottom:1px solid #e5ecf3}}th{{background:#183950;color:white}}
tr:hover{{background:#e5f7f5}}td:first-child{{font-weight:600}}
</style><body><header>BreezeX &nbsp; / &nbsp; Automation</header><h1>Strategy monitor</h1>
<p>Snapshot at {_cell(data['as_of'])} · Local engine state · Times in milliseconds</p>
<section>{cards}</section><h2>Execution</h2>{table(columns)}
<h2>Runtime</h2>{table(timings)}
<p>Portfolio risk breach: {_cell(data['portfolio_risk_breach'])} ·
Active alert subscriptions: {data['alerts']['subscriptions']} · Dropped alerts: {data['alerts']['dropped']} ·
Handler errors: {data['alerts']['callback_errors']}</p>
<p>Refresh by exporting a new snapshot. Verify positions with your broker.</p></body></html>"""


class MonitorMixin:
    def get_strategy_runtime(self, name):
        """Return per-registration counters since registration or restoration."""
        with self._lock:
            key = self._registration(name).definition.name.casefold()
            return self._runtime[key].snapshot(perf_counter())

    def get_strategy_dashboard(self):
        """Collect local state without broker calls, quotes or risk re-evaluation."""
        with self._lock:
            now = perf_counter()
            rows = {}
            totals = Counter()
            for key, record in self._strategies.items():
                definition = record.definition
                execution = record.execution
                recovered = key in self._recovery
                position = ("RECOVERY" if recovered else "UNBOUND" if not execution else
                            "PENDING" if getattr(execution, "pending_id", None) else
                            "UNKNOWN" if getattr(execution, "status", None) == "UNKNOWN" else
                            "OPEN" if execution.entry_id else "FLAT")
                row = self._runtime[key].snapshot(now)
                row.update(name=definition.name, symbol=definition.symbol, status=record.status,
                           mode=definition.config.mode, position=position,
                           reconciliation=self._checks.get(key, ({},))[0].get("status"),
                           risk_breach=getattr(self._risk_guards.get(key), "breach", None))
                rows[definition.name] = row
                totals.update(dict(running=record.status == "RUNNING", paused=record.status == "PAUSED",
                                   busy=row["busy"], recovery=recovered, fills=row["fills"], errors=row["errors"]))
            alerts = dict(subscriptions=len(self._alerts), queued=0, dropped=0, callback_errors=0)
            for subscription in self._alerts.values():
                stats = subscription.snapshot()
                for key in ("queued", "dropped", "callback_errors"):
                    alerts[key] += stats[key]
            summary = dict(strategies=len(rows), **{k: totals[k] for k in
                           ("running", "paused", "busy", "recovery", "fills", "errors")})
            return dict(as_of=datetime.now(trading_calendar.IST), summary=summary, strategies=rows, alerts=alerts,
                        scheduler_running=self._scheduler_stop is not None, parallel=self._multi_running,
                        portfolio_risk_breach=getattr(self._risk_guards.get(None), "breach", None))

    def export_strategy_dashboard(self, path):
        """Write a standalone private HTML snapshot to a new file."""
        document = _html(self.get_strategy_dashboard())
        with open(os.fspath(path), "x", encoding="utf-8",
                  opener=lambda p, flags: os.open(p, flags, 0o600)) as output:
            output.write(document)
        return Path(path)
