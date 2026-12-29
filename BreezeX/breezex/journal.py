"""Execution journal and realized performance for a single account mode."""
from decimal import Decimal, localcontext

from .charges import _money, _total
from .exceptions import ValidationError
from .portfolio import _exchange
from .realized import live_realized
from .symbol_mapper import normalize

_COLUMNS = ("timestamp", "trading_mode", "order_id", "execution_id", "tradingsymbol", "exchange",
            "action", "quantity", "execution_price", "event", "closed_quantity", "average_before",
            "net_quantity", "average_after", "realized_pnl")


class JournalMixin:
    def _journal_rows(self, tradingsymbol, exchange, mode, opening_positions):
        name = normalize(tradingsymbol) if tradingsymbol is not None else None
        segment = _exchange(exchange) if exchange is not None else None
        source = self._daily_mode(mode)
        if source == "PAPER":
            if opening_positions is not None:
                raise ValidationError("Opening positions apply only to LIVE execution history.")
            router = self._stream.ticks
            with router.condition:
                rows = list(router.paper.journal)
            rows = [row for row in rows if (not name or row["tradingsymbol"] == name)
                    and (not segment or row["exchange"] == segment)]
        else:
            rows = []
            live_realized(self, self._session, segment, name, opening_positions, journal=rows)
            rows.sort(key=lambda row: row["timestamp"])
        return source, rows

    def get_trade_report(self, tradingsymbol=None, *, exchange=None, mode=None, opening_positions=None):
        """New DataFrame of executions for this PAPER client or today's reconciled LIVE trades."""
        import pandas as pd
        source, rows = self._journal_rows(tradingsymbol, exchange, mode, opening_positions)
        records = []
        for row in rows:
            record = dict(row, trading_mode=source)
            for field in ("execution_price", "average_before", "average_after", "realized_pnl"):
                if record[field] is not None:
                    record[field] = float(record[field])
            records.append(record)
        return pd.DataFrame.from_records(records, columns=_COLUMNS)

    def get_performance_summary(self, tradingsymbol=None, *, exchange=None, mode=None,
                                opening_positions=None, charges=None):
        """Gross realized statistics per closing execution, with optional aggregate INR charges."""
        with localcontext() as ctx:
            ctx.prec = 48
            fees = None if charges is None else _total(charges)
            source, rows = self._journal_rows(tradingsymbol, exchange, mode, opening_positions)
            gains = [r["realized_pnl"] for r in rows if r["closed_quantity"]]
            wins = [g for g in gains if g > 0]
            losses = [g for g in gains if g < 0]
            profit, loss = sum(wins, Decimal(0)), sum(losses, Decimal(0))
            running = peak = drawdown = Decimal(0)
            for gain in gains:
                running += gain
                peak = max(peak, running)
                drawdown = max(drawdown, peak - running)
            return dict(
                trading_mode=source, executions=len(rows), closing_executions=len(gains),
                wins=len(wins), losses=len(losses), breakeven=len(gains) - len(wins) - len(losses),
                win_rate_pct=float(_money(Decimal(100 * len(wins)) / len(gains))) if gains else None,
                gross_profit=float(_money(profit)), gross_loss=float(_money(loss)),
                realized_pnl=float(_money(running)), max_drawdown=float(_money(drawdown)),
                best_trade=float(_money(max(gains))) if gains else None,
                worst_trade=float(_money(min(gains))) if gains else None,
                average_pnl=float(_money(running / len(gains))) if gains else None,
                profit_factor=float(profit / -loss) if loss else None,
                charges=float(fees) if fees is not None else None,
                net_realized_pnl=float(_money(running - fees)) if fees is not None else None,
            )
