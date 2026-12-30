"""Bounded, engine-local strategy history. Never retain raw callbacks or client objects."""
from collections import deque
from copy import deepcopy
import json
import logging
import os
import re

from . import logger, trading_calendar
from .exceptions import ValidationError


def _filter(value):
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValidationError("Journal filters must be nonempty strings.")
    return value.strip().casefold()


class JournalMixin:
    def _init_journal(self, rows=()):
        self._journal = deque(rows, maxlen=1000)

    def _record(self, definition, kind, status, **fields):
        # Writers hold the registry lock, including parallel strategy workers.
        seq = self._journal[-1]["sequence"] + 1 if self._journal else 1
        row = dict(sequence=seq, timestamp=trading_calendar._now(), name=definition.name,
                   symbol=definition.symbol, mode=definition.config.mode, event=kind, status=status)
        row.update(fields)
        self._journal.append(row)
        if kind in ("SIGNAL", "EXECUTION"):
            self._runtime[definition.name.casefold()].observe(row)
        for subscription in self._alerts.values():
            subscription.push(row)
        logger._event(logging.ERROR if kind == "ERROR" else logging.INFO,
                      "strategy sequence=%d event=%s mode=%s status=%s", seq, kind, row["mode"], status)

    def _record_signal(self, definition, event, emitted=True):
        report = event.get("execution")
        fields = dict(trigger=event["trigger"], signal=event["signal"], candle_end=event.get("candle_end"))
        if report is None:
            self._record(definition, "SIGNAL", "EMITTED" if emitted else "SUPPRESSED", **fields)
            return
        for key in ("action", "order_id", "quantity", "filled_quantity", "limit_price", "fill_price",
                    "filled_at", "observed_at", "gross_pnl", "execution_sequence", "failed_leg",
                    "requested_quantity", "observed_quantity", "rollback"):
            if key in report:
                fields[key] = report[key]
        for key in ("closed_legs", "delta_hedge", "leg_protection", "triggered_legs", "remaining_legs"):
            value = event.get(key) or report.get(key)
            if value:
                fields[key] = deepcopy(value)
        premium = event.get("premium_protection") or report.get("premium_protection")
        if premium:
            fields["premium_protection"] = deepcopy(premium)
        if report.get("action") == "HEDGE" and report.get("symbol"):
            fields.update(contract=report["symbol"], side=report["side"])
        if report.get("contract"):
            fields["contract"] = report["contract"]["symbol"]
        if report.get("legs"):
            fields["legs"] = {name: {k: leg[k] for k in ("symbol", "order_id", "side", "quantity",
                                                        "fill_price") if k in leg}
                              for name, leg in report["legs"].items()}
        # Some execution reasons contain arbitrary exception text.
        for key, reason in (("reason", report.get("reason")), ("signal_reason", event.get("reason"))):
            if isinstance(reason, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", reason):
                fields[key] = reason
        self._record(definition, "EXECUTION", report["status"], **fields)

    def get_strategy_logs(self, name=None, *, event=None, status=None, limit=None):
        """Return detached chronological rows, applying the most recent limit after filtering."""
        filters = {k: _filter(v) for k, v in (("name", name), ("event", event), ("status", status))}
        if limit is not None and (type(limit) is not int or limit < 1):
            raise ValidationError("Use a positive integer limit.")
        with self._lock:
            rows = [r for r in self._journal if all(v is None or r[k].casefold() == v
                                                   for k, v in filters.items())]
            return deepcopy(rows if limit is None else rows[-limit:])

    def get_execution_journal(self, name=None, *, status=None, limit=None):
        """Include submissions, terminal updates, skipped and blocked decisions."""
        return self.get_strategy_logs(name, event="EXECUTION", status=status, limit=limit)

    def export_execution_journal(self, path, name=None, *, status=None):
        """Create a private JSON Lines file without overwriting existing files."""
        rows = self.get_execution_journal(name, status=status)
        with open(os.fspath(path), "x", encoding="utf-8",
                  opener=lambda p, flags: os.open(p, flags, 0o600)) as output:
            for row in rows:
                output.write(json.dumps(row, default=str, ensure_ascii=False) + "\n")
        return len(rows)
