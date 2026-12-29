"""Explicit, session-bound LIVE execution for a single exact trading symbol."""
from dataclasses import dataclass, replace
from decimal import Decimal

from . import trading_calendar as calendar
from .automation_protection import Protection
from .exceptions import BreezeXError, OrderOutcomeUnknown, ValidationError
from .exits import _check_pending
from .orders import _price


def connection_stamp(client, *, poll=False):
    streams = [client._stream]
    if client._order_updates.mode == "LIVE":
        streams.append(client._order_updates.stream)
    stamps = []
    for stream in streams:
        if poll:
            stream.status()
        socket = stream.socket
        generation = stream.generation
        if (stream.state != "connected" or stream.restoring or stream.lost.is_set()
                or socket is None or not socket.connected or socket is not stream.socket):
            return None
        stamps.append(generation)
    return tuple(stamps)


@dataclass(frozen=True, slots=True)
class LiveExecution:
    client: object
    quantity: int
    generation: int
    entry_id: str | None = None
    held: int = 0
    pending_id: str | None = None
    action: str | None = None
    status: str = "READY"
    protection: Protection | None = None
    prior_orders: frozenset = frozenset()
    connection: tuple | None = None
    sizing = None

    def snapshot(self):
        return dict(mode="LIVE", quantity=self.quantity, entry_order_id=self.entry_id,
                    held_quantity=self.held, pending_order_id=self.pending_id,
                    pending_action=self.action, status=self.status)

    def check_mode(self):
        if self.client.get_trading_mode() != "LIVE" or self.client._mode_generation != self.generation:
            raise ValidationError("LIVE binding invalidated by a mode or session change. Reconcile before rebinding.")

    def _quote(self, definition):
        limit = min(5, definition.config.max_age_seconds)
        tick = self.client.get_cached_tick(definition.symbol, max_age_seconds=limit)
        now = calendar._now()
        if (not tick or not tick.get("last_trade_time") or
                not 0 <= (now - tick["last_trade_time"]).total_seconds() <= limit):
            raise ValidationError("STALE_QUOTE")
        return tick

    def _traded_orders(self, order):
        # Compare all same-stock trades conservatively, including other expiries.
        rows = self.client.get_tradebook(exchange=order.exchange, mode="LIVE")
        if rows.stock_code.isna().any():
            raise ValidationError("Cannot verify broker trade ownership.")
        return frozenset(rows.loc[rows.stock_code == order.stock_code, "order_id"])

    def execute(self, definition, event, reentry, before_live=None):
        side = event["signal"]
        action = {"BUY": "ENTRY", "SELL": "EXIT"}.get(side)

        def blocked(reason, status="BLOCKED"):
            return self, dict(mode="LIVE", action=action, status=status, reason=reason, order_id=None)

        self.check_mode()
        if self.pending_id or self.status == "UNKNOWN":
            return blocked("RECONCILE_ORDER")
        if not action:
            return blocked("NO_DIRECTION", "SKIPPED")
        entering = side == "BUY"
        if entering == bool(self.held):
            return blocked("POSITION_EXISTS" if entering else "FLAT", "SKIPPED")
        if entering:
            reason = reentry.snapshot(calendar._now())["blocked_reason"]
            if reason:
                return blocked(reason, "SKIPPED")
        client, symbol = self.client, definition.symbol
        exchange = definition.exchange or "NSE"
        quantity = self.quantity if entering else self.held
        session = client._session
        with session.lock:
            self.check_mode()
            try:
                tick = self._quote(definition)
                order = client.validate_order(symbol, exchange=exchange, transaction_type=side,
                                              quantity=quantity, order_type="LIMIT", price=tick["ltp"],
                                              validity="IOC", require_market_open=True)
                if entering and self.protection and any(
                        d and d >= order.price for d in (self.protection.stoploss, self.protection.trail_amount)):
                    return blocked("INVALID_STOP_DISTANCE")
                _check_pending(client, session, order)
                trades = self._traded_orders(order)
                if not entering and trades != self.prior_orders | {self.entry_id}:
                    return blocked("POSITION_CHANGED")
                if client.get_net_quantity(symbol, exchange=exchange, mode="LIVE") != self.held:
                    return blocked("POSITION_CHANGED")
                def verify(fresh):
                    # The request budget and account checks may wait. Check again at the write boundary.
                    self.check_mode()
                    if not self.connection or connection_stamp(client) != self.connection:
                        raise ValidationError("CONNECTION_CHANGED")
                    if (fresh.stock_code, fresh.quantity, fresh.transaction_type, fresh.price) != (
                            order.stock_code, quantity, side, order.price):
                        raise ValidationError("ORDER_CHANGED")
                    latest = self._quote(definition)
                    if latest["ltp"] != tick["ltp"]:
                        raise ValidationError("QUOTE_CHANGED")
                    now = calendar._now()
                    if not calendar.is_market_open(now, exchange, index_expiry=definition.index_expiry,
                                                   cas=definition.cas):
                        raise ValidationError("MARKET_CLOSED")
                    if before_live:
                        before_live(definition, fresh, event)
                    if event.get("trigger") == "PROTECTION":
                        return
                    local = now.replace(tzinfo=None)
                    if event["is_closed"]:
                        if (latest["last_trade_time"].replace(tzinfo=None) < event["candle_end"] or
                                (local - event["candle_end"]).total_seconds() > definition.config.max_age_seconds):
                            raise ValidationError("STALE_SIGNAL")
                    elif local >= event["candle_end"] or (latest["last_trade_time"], latest["ltp"]) != (
                            event["last_trade_time"], event["ltp"]):
                        raise ValidationError("TICK_CHANGED")

                options = dict(exchange=exchange, quantity=quantity, price=order.price,
                               validity="IOC", confirm_live=True, _automation_check=verify)
                if entering:
                    oid = client.place_order(symbol, order_type="LIMIT", transaction_type="BUY", **options)
                else:
                    oid = client.exit_position(symbol, **options)
            except OrderOutcomeUnknown:
                _, report = blocked("RECONCILE_WITH_BROKER", "UNKNOWN")
                return replace(self, status="UNKNOWN", action=action), report
            except BreezeXError as exc:
                return blocked(str(exc))
            updated = replace(self, pending_id=oid, action=action, status="SUBMITTED",
                              prior_orders=trades if entering else self.prior_orders)
            return updated, dict(mode="LIVE", action=action, status="SUBMITTED",
                                 order_id=oid, quantity=quantity, limit_price=order.price)

    def refresh(self, definition, *, recovered=False):
        """Read only. No new signal is eligible while the acknowledgement is unresolved."""
        if not recovered:
            self.check_mode()
        client = self.client
        exchange = definition.exchange or "NSE"
        oid = self.pending_id
        if not oid:
            return self, None
        details = client.get_order_details(oid, exchange=exchange)
        if (details["order_id"] != oid or details["exchange"] != exchange
                or details["trading_mode"] != "LIVE"):
            raise ValidationError("Mismatched LIVE order details.")
        if not details["is_terminal"]:
            return replace(self, status=details["status"]), None
        entering = self.action == "ENTRY"
        expected = self.quantity if entering else self.held
        filled = details["filled_quantity"]
        if (details["quantity"] != expected or type(filled) is not int or not 0 <= filled <= expected
                or (details["status"] == "FILLED" and filled != expected)
                or (details["status"] in ("REJECTED", "CANCELLED", "EXPIRED") and filled)):
            raise ValidationError("Unverified terminal order quantity. Reconcile with the broker.")
        remaining = filled if entering else self.held - filled
        if client.get_net_quantity(definition.symbol, exchange=exchange, mode="LIVE") != remaining:
            raise ValidationError("Broker position does not yet match the order. Reconcile before continuing.")
        price = None
        if filled:
            trades = client.get_tradebook(order_id=oid, exchange=exchange)
            expected_side = "BUY" if entering else "SELL"
            if (trades.empty or sum(trades.quantity) != filled or
                    not trades.action.eq(expected_side).all() or not trades.order_id.eq(oid).all()):
                raise ValidationError("Awaiting matching broker fills. Check the order before continuing.")
            price = sum(q * p for q, p in zip(trades.quantity, trades.execution_price)) / filled
        if not recovered:
            self.check_mode()
        observed = calendar._now()
        policy = self.protection
        if policy and not remaining:
            policy = policy.reset()
        elif policy and entering:
            policy = replace(policy, entry=price, peak=price, last_trade_time=observed.replace(microsecond=0))
        updated = replace(self, pending_id=None, action=None, held=remaining, status=details["status"],
                          entry_id=(oid if entering else self.entry_id) if remaining else None,
                          protection=policy, prior_orders=self.prior_orders | {oid} if remaining else frozenset())
        return updated, dict(mode="LIVE", action=self.action, order_id=oid, status=details["status"],
                             quantity=expected, filled_quantity=filled, fill_price=price, observed_at=observed)

    def monitor(self, definition, risk=None, before_live=None):
        self.check_mode()
        if not self.protection:
            return self, None, None
        tick = self._quote(definition)
        stamp = tick["last_trade_time"]
        if self.protection.last_trade_time and stamp < self.protection.last_trade_time:
            return self, None, None
        price = _price(tick["ltp"], Decimal("0.01"), "ltp")
        policy = self.protection.observe(price, stamp)
        updated = replace(self, protection=policy)
        if not policy.triggered:
            return updated, None, None
        event = dict(name=definition.name, symbol=definition.symbol, timeframe=definition.config.timeframe,
                     trigger="PROTECTION", signal="SELL", reason=policy.triggered, is_closed=False,
                     candle_end=None, ltp=price, last_trade_time=stamp, values={}, protection=policy.snapshot())
        updated, event["execution"] = updated.execute(definition, event, None, before_live)
        return updated, event, None
