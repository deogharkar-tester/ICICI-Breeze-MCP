"""Opt-in long-only PAPER execution for registered strategy signals."""
from dataclasses import asdict, dataclass, replace
from decimal import Decimal

from . import trading_calendar as calendar
from .automation_protection import Protection
from .automation_sizing import EntrySizing
from .orders import _price
from .exceptions import BreezeXError, ValidationError


@dataclass(frozen=True, slots=True)
class PaperExecution:
    client: object
    quantity: int | None
    sizing: EntrySizing | None = None
    entry_id: str | None = None
    protection: Protection | None = None

    def snapshot(self):
        result = dict(mode="PAPER", quantity=self.quantity, entry_order_id=self.entry_id)
        if self.sizing:
            result["sizing"] = asdict(self.sizing)
        return result

    def execute(self, definition, event, reentry, guard=None):
        client = self.client
        symbol = definition.symbol
        exchange = definition.exchange or "NSE"
        side = event["signal"]
        action = {"BUY": "ENTRY", "SELL": "EXIT"}.get(side)

        def skip(reason):
            return self, dict(action=action, status="SKIPPED", reason=reason, order_id=None)

        if action is None:
            return skip("NO_DIRECTION")
        router = client._stream.ticks
        # Use the same lock order as PAPER placement. No fills can race the ownership check.
        with client._mode_lock, router.condition:
            if client.get_trading_mode() != "PAPER":
                raise ValidationError("Automatic execution requires PAPER mode.")
            book = router.paper
            reason = self._position_guard(book, symbol, exchange, side)
            if reason:
                return skip(reason)
            limit = min(5, definition.config.max_age_seconds)
            tick = client.get_cached_tick(symbol, max_age_seconds=limit)
            now = calendar._now()
            if (not tick or not tick.get("last_trade_time") or
                    not 0 <= (now - tick["last_trade_time"]).total_seconds() <= limit):
                return skip("STALE_QUOTE")
            local = now.replace(tzinfo=None)
            if not calendar.is_market_open(now, exchange, index_expiry=definition.index_expiry,
                                           cas=definition.cas):
                return skip("MARKET_CLOSED")
            if side == "BUY":
                # A manual exit can occur between the poll and the final order lock.
                if self.entry_id:
                    return skip("RECONCILE_EXIT")
                reason = reentry.snapshot(now)["blocked_reason"]
                if reason:
                    return skip(reason)
            if definition.config.trigger == "TICK":
                if local >= event["candle_end"]:
                    return skip("STALE_SIGNAL")
                source = tick if symbol == event["symbol"] else client.get_cached_tick(
                    event["symbol"], max_age_seconds=limit)
                if (not source or (source["last_trade_time"], source["ltp"]) !=
                        (event["last_trade_time"], event["ltp"])):
                    return skip("TICK_CHANGED")
            elif (local - event["candle_end"]).total_seconds() > definition.config.max_age_seconds:
                return skip("STALE_SIGNAL")
            elif tick["last_trade_time"].replace(tzinfo=None) < event["candle_end"]:
                return skip("PRE_CLOSE_QUOTE")
            price = tick["ltp"]
            if side == "BUY" and self.protection:
                distances = (self.protection.stoploss, self.protection.trail_amount)
                if any(d is not None and d >= Decimal(str(price)) for d in distances):
                    return skip("INVALID_STOP_DISTANCE")
            if side == "BUY" and self.sizing:
                try:
                    plan = self.sizing.plan(client, definition, price, self.protection)
                except BreezeXError as exc:
                    return self, dict(action=action, status="BLOCKED", reason=str(exc), order_id=None)
                # A shared ledger read can wait for another writer. Recheck before submission.
                checked = calendar._now()
                if not plan["quantity"]:
                    updated, report = skip("INSUFFICIENT_BUDGET")
                elif (not 0 <= (checked - tick["last_trade_time"]).total_seconds() <= limit
                      or client.get_cached_tick(symbol, max_age_seconds=limit) != tick):
                    updated, report = skip("STALE_QUOTE")
                elif not calendar.is_market_open(checked, exchange, index_expiry=definition.index_expiry,
                                                 cas=definition.cas):
                    updated, report = skip("MARKET_CLOSED")
                else:
                    candidate = replace(self, quantity=plan["quantity"])
                    updated, report = candidate._submit(symbol, exchange, side, price, tick["last_trade_time"], guard)
                    if report["status"] != "FILLED":
                        updated = self
                report["sizing"] = plan
                return updated, report
            return self._submit(symbol, exchange, side, price, tick["last_trade_time"], guard)

    def _submit(self, symbol, exchange, side, price, stamp, guard=None):
        client = self.client
        action = "ENTRY" if side == "BUY" else "EXIT"
        options = dict(exchange=exchange, quantity=self.quantity, validity="IOC",
                       price=price, paper_price=price, confirm_live=False)
        try:
            if side == "BUY":
                if guard:
                    guard(Decimal(str(price)) * self.quantity, 1)
                oid = client.place_order(symbol, transaction_type="BUY", order_type="LIMIT", **options)
            else:
                oid = client.exit_position(symbol, **options)
        except BreezeXError as exc:
            return self, dict(action=action, status="BLOCKED", reason=str(exc), order_id=None)
        order = client.get_paper_order(oid)
        updated = self
        if order["status"] == "FILLED":
            protection = self.protection
            if protection:
                protection = protection.reset()
                if side == "BUY":
                    fill = order["fill_price"]
                    protection = replace(protection, entry=fill, peak=fill, last_trade_time=stamp)
            updated = replace(self, entry_id=oid if side == "BUY" else None, protection=protection,
                              quantity=None if self.sizing and side == "SELL" else self.quantity)
        return updated, dict(action=action, status=order["status"], order_id=oid,
                             quantity=self.quantity, fill_price=order["fill_price"], filled_at=order["filled_at"])

    def _position_guard(self, book, symbol, exchange, side):
        client = self.client
        if any(client.get_paper_order(oid)["status"] == "OPEN"
               for oid in tuple(book.pending.get(symbol, ()))):
            return "PENDING_ORDER"
        net = book.open_costs.get((symbol, exchange), (0, None))[0]
        if side == "BUY" and net:
            return "POSITION_EXISTS"
        if side == "SELL":
            if not net:
                return "FLAT"
            latest = next((row for row in reversed(book.journal)
                           if row["tradingsymbol"] == symbol and row["exchange"] == exchange), None)
            if net != self.quantity or not latest or latest["order_id"] != self.entry_id:
                return "POSITION_CHANGED"

    def monitor(self, definition, risk=None):
        """Check one cached quote and attempt at most one exit under the paper book lock."""
        client = self.client
        symbol, exchange = definition.symbol, definition.exchange or "NSE"
        router = client._stream.ticks
        limit = min(5, definition.config.max_age_seconds)
        with client._mode_lock, router.condition:
            if client.get_trading_mode() != "PAPER":
                raise ValidationError("Automatic protection requires PAPER mode.")
            book = router.paper
            if not book.open_costs.get((symbol, exchange), (0, None))[0]:
                # Reconcile manual and portfolio exits using the actual journal fill time.
                closed = next(row["timestamp"] for row in reversed(book.journal)
                              if row["tradingsymbol"] == symbol and row["exchange"] == exchange)
                policy = self.protection.reset() if self.protection else None
                return replace(self, entry_id=None, protection=policy,
                               quantity=None if self.sizing else self.quantity), None, closed
            if not self.protection and not risk:
                return self, None, None
            tick = client.get_cached_tick(symbol, max_age_seconds=limit)
            now = calendar._now()
            stamp = tick.get("last_trade_time") if tick else None
            if (not stamp or (self.protection and stamp < self.protection.last_trade_time) or
                    not 0 <= (now - stamp).total_seconds() <= limit or
                    not calendar.is_market_open(now, exchange, index_expiry=definition.index_expiry,
                                                cas=definition.cas)):
                return self, None, None
            order = book.orders[self.entry_id]["order"]
            price = _price(tick["ltp"], order.tick_size, "ltp")
            state = self.protection.observe(price, stamp) if self.protection else None
            updated = replace(self, protection=state)
            if not risk and not state.triggered:
                return updated, None, None
            reason = self._position_guard(book, symbol, exchange, "SELL")
            if reason:
                report = dict(action="EXIT", status="SKIPPED", reason=reason, order_id=None)
            else:
                updated, report = updated._submit(symbol, exchange, "SELL", price, stamp)
            event = dict(name=definition.name, symbol=symbol, timeframe=definition.config.timeframe,
                         trigger="RISK" if risk else "PROTECTION", is_closed=False, candle_end=None, values={},
                         signal="SELL", reason=risk or state.triggered, ltp=price, last_trade_time=stamp,
                         protection=state.snapshot() if state else None, execution=report)
            return updated, event, report.get("filled_at")
