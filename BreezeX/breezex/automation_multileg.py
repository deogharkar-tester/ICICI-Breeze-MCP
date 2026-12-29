"""Coordinated same-expiry option baskets in the local PAPER book."""
from collections.abc import Mapping
from copy import copy
from dataclasses import asdict, dataclass, replace
from decimal import Decimal

from . import trading_calendar as calendar
from .automation_fno import Route, Contract
from .automation_protection import Protection
from .exceptions import BreezeXError, ValidationError
from .orders import _price


@dataclass(frozen=True, slots=True)
class Leg:
    name: str
    direction: str
    route: Route


def configure_legs(legs, expiry):
    if not isinstance(legs, Mapping) or len(legs) < 2:
        raise ValidationError("Supply at least two named option legs.")
    result = {}
    for name, spec in legs.items():
        if not isinstance(name, str) or not name.isidentifier() or name.casefold() in result:
            raise ValidationError("Use distinct leg identifiers.")
        if (not isinstance(spec, Mapping) or not {"instrument", "direction"} <= spec.keys()
                or spec.keys() - {"instrument", "direction", "strike", "steps", "lots"}):
            raise ValidationError("Supply instrument, direction and optional strike, steps and lots.")
        direction = str(spec["direction"]).strip().upper()
        route = Route.configure(spec["instrument"], expiry, spec.get("strike"),
                                spec.get("steps", 1), spec.get("lots", 1))
        if route.product == "FUT" or direction not in ("LONG", "SHORT") or route.lots is None:
            raise ValidationError("Use LONG or SHORT option legs with positive lots.")
        result[name.casefold()] = Leg(name, direction, route)
    return tuple(result.values())


@dataclass(frozen=True, slots=True)
class Position:
    name: str
    contract: Contract
    units: int
    entry_id: str | None = None
    entry_price: Decimal | None = None


def _commit(client, orders, entering, verify):
    """Stage IOC fills under the caller's mode and quote locks. Publish only a full basket."""
    book = client._stream.ticks.paper
    staged = copy(book)
    staged.orders = book.orders.copy()
    staged.realized = book.realized.copy()
    staged.open_costs = book.open_costs.copy()
    staged.pending = {}
    staged.journal = []
    staged.notify = None
    if entering:
        client._entry_guard("PAPER")
        client._guard_daily("PAPER")
    fills = []
    for order in orders:
        client._order_safety.check(order)
        if entering:
            client._guard_trades(order, paper_book=staged)
        oid = staged.place(order, order.price)
        row = staged.orders[oid]
        if row["status"] != "FILLED":
            raise ValidationError("Incomplete simulated basket fill.")
        if not entering:
            row["is_exit"] = True
        fills.append(row)
    verify()
    book.orders.update((r["order_id"], r) for r in fills)
    book.journal.extend(staged.journal)
    book.realized, book.open_costs = staged.realized, staged.open_costs
    book.fill_day, book.day_start, book.carried = staged.fill_day, staged.day_start, staged.carried
    for row in fills:
        client._order_safety.record(row["order"], row["order_id"])
    if book.notify:
        for row in fills:
            book.notify(row, "PLACED")
    return fills


@dataclass(frozen=True, slots=True)
class BasketExecution:
    client: object
    legs: tuple
    active: tuple = ()
    protection: Protection | None = None
    sizing = None

    @property
    def entry_id(self):
        return self.active[0].entry_id if self.active else None

    def snapshot(self):
        return dict(mode="PAPER", legs={leg.name: asdict(leg) for leg in self.legs},
                    active_legs={p.name: asdict(p) for p in self.active})

    def resolve(self, definition, spot_price=None, candle_end=None):
        if self.active:
            return self.active
        positions = []
        for leg in self.legs:
            contract = leg.route.resolve(self.client, definition, spot_price, candle_end=candle_end)
            units = contract.lot_size * leg.route.lots
            positions.append(Position(leg.name, contract, units if leg.direction == "LONG" else -units))
        if len({p.contract.symbol for p in positions}) != len(positions):
            raise ValidationError("Multiple legs resolve to the same contract.")
        if len({p.contract.expiry for p in positions}) != 1:
            raise ValidationError("All legs must share one expiry.")
        return tuple(positions)

    def _marks(self, positions, definition, event=None):
        now = calendar._now()
        limit = min(5, definition.config.max_age_seconds)
        prices, stamps = [], []
        for p in positions:
            tick = self.client.get_cached_tick(p.contract.symbol, max_age_seconds=limit)
            stamp = tick.get("last_trade_time") if tick else None
            if not stamp or not 0 <= (now - stamp).total_seconds() <= limit:
                raise ValidationError(f"Missing or stale quote for {p.name}.")
            if event and event.get("is_closed") and stamp.replace(tzinfo=None) < event["candle_end"]:
                raise ValidationError(f"Quote precedes candle close for {p.name}.")
            increment = (self.client._stream.ticks.paper.orders[p.entry_id]["order"].tick_size
                         if p.entry_id else Decimal("0.01"))
            prices.append(_price(tick["ltp"], increment, "ltp"))
            stamps.append(stamp)
        return prices, max(stamps)

    def _trade(self, positions, prices, entering, definition, event=None):
        client = self.client
        book = client._stream.ticks.paper
        orders = []
        for p, price in zip(positions, prices):
            symbol = p.contract.symbol
            if any(client.get_paper_order(oid)["status"] == "OPEN"
                   for oid in tuple(book.pending.get(symbol, ()))):
                raise ValidationError(f"Pending order for {p.name}.")
            net = book.open_costs.get((symbol, "NFO"), (0, None))[0]
            if entering and net:
                raise ValidationError(f"Existing position for {p.name}.")
            if not entering:
                last = next((r for r in reversed(book.journal)
                             if r["tradingsymbol"] == symbol and r["exchange"] == "NFO"), None)
                if net != p.units or not last or last["order_id"] != p.entry_id:
                    raise ValidationError(f"Position changed for {p.name}.")
            side = "BUY" if (p.units > 0) == entering else "SELL"
            order = client.validate_order(symbol, exchange="NFO", transaction_type=side,
                                          quantity=abs(p.units), order_type="LIMIT", validity="IOC",
                                          price=price, require_market_open=True)
            if order.trading_mode != "PAPER" or order.lot_size != p.contract.lot_size:
                raise ValidationError("Trading mode or lot size changed.")
            orders.append(order)
        def verify():
            # Guard checks can wait on a shared ledger. Discard the entire staged fill if data aged out.
            current, _ = self._marks(positions, definition, event)
            now = calendar._now()
            first = positions[0].contract
            if current != prices or not calendar.is_market_open(
                    now, "NFO", index_expiry=first.expiry if first.index else None):
                raise ValidationError("Basket prices changed or market closed.")
            if event:
                end = event["candle_end"]
                local = now.replace(tzinfo=None)
                if event["is_closed"]:
                    stale = (local - end).total_seconds() > definition.config.max_age_seconds
                else:
                    stale = local >= end or (now - event["last_trade_time"]).total_seconds() > definition.config.max_age_seconds
                if stale:
                    raise ValidationError("Signal expired before basket execution.")

        fills = _commit(client, orders, entering, verify)
        active = tuple(replace(p, entry_id=r["order_id"], entry_price=r["fill_price"])
                       for p, r in zip(positions, fills)) if entering else ()
        policy = self.protection.reset() if self.protection else None
        if entering and policy:
            policy = replace(policy, entry=Decimal(0), peak=Decimal(0))
        legs = {p.name: dict(symbol=p.contract.symbol, order_id=r["order_id"],
                             side=r["order"].transaction_type, quantity=abs(p.units), fill_price=r["fill_price"])
                for p, r in zip(positions, fills)}
        report = dict(action="ENTRY" if entering else "EXIT", status="FILLED", legs=legs,
                      filled_at=max(r["filled_at"] for r in fills))
        if not entering:
            report["gross_pnl"] = self._pnl(prices)
        return replace(self, active=active, protection=policy), report

    def _pnl(self, prices):
        return sum((price - p.entry_price) * p.units for p, price in zip(self.active, prices))

    def execute(self, definition, event, reentry, guard=None):
        signal = event["signal"]
        entering = signal == "BUY"
        action = {"BUY": "ENTRY", "SELL": "EXIT"}.get(signal)
        if not action:
            return self, dict(action=None, status="SKIPPED", reason="NO_DIRECTION")
        client = self.client
        with client._mode_lock, client._stream.ticks.condition:
            if client.get_trading_mode() != "PAPER":
                raise ValidationError("Basket execution requires PAPER mode.")
            if entering == bool(self.active):
                return self, dict(action=action, status="SKIPPED", reason="POSITION_EXISTS" if entering else "FLAT")
            if entering:
                reason = reentry.snapshot(calendar._now())["blocked_reason"]
                if reason:
                    return self, dict(action=action, status="SKIPPED", reason=reason)
            try:
                if not event["is_closed"]:
                    source = client.get_cached_tick(definition.symbol, max_age_seconds=definition.config.max_age_seconds)
                    if not source or (source["last_trade_time"], source["ltp"]) != (event["last_trade_time"], event["ltp"]):
                        raise ValidationError("Underlying tick changed.")
                positions = self.resolve(definition, event.get("ltp"), event["candle_end"])
                prices, _ = self._marks(positions, definition, event)
                if entering and guard:
                    guard(sum(abs(p.units) * price for p, price in zip(positions, prices)), len(positions))
                return self._trade(positions, prices, entering, definition, event)
            except BreezeXError as exc:
                return self, dict(action=action, status="BLOCKED", reason=str(exc))

    def monitor(self, definition, risk=None):
        client = self.client
        with client._mode_lock, client._stream.ticks.condition:
            if client.get_trading_mode() != "PAPER":
                raise ValidationError("Basket monitoring requires PAPER mode.")
            book = client._stream.ticks.paper
            symbols = {p.contract.symbol for p in self.active}
            if all((s, "NFO") not in book.open_costs for s in symbols):
                closed = next(r["timestamp"] for r in reversed(book.journal) if r["tradingsymbol"] in symbols)
                policy = self.protection.reset() if self.protection else None
                return replace(self, active=(), protection=policy), None, closed
            contract = self.active[0].contract
            if (not self.protection and not risk) or not calendar.is_market_open(
                    calendar._now(), "NFO", index_expiry=contract.expiry if contract.index else None):
                return self, None, None
            try:
                prices, stamp = self._marks(self.active, definition)
            except BreezeXError:
                return self, None, None
            pnl = self._pnl(prices)
            state = self.protection.observe(pnl, stamp) if self.protection else None
            updated = replace(self, protection=state)
            if not risk and not state.triggered:
                return updated, None, None
            try:
                updated, report = updated._trade(self.active, prices, False, definition)
            except BreezeXError as exc:
                report = dict(action="EXIT", status="BLOCKED", reason=str(exc))
            return updated, dict(name=definition.name, symbol=definition.symbol, timeframe=definition.config.timeframe,
                                 signal="SELL", trigger="RISK" if risk else "PROTECTION", reason=risk or state.triggered, gross_pnl=pnl,
                                 last_trade_time=stamp, is_closed=False, candle_end=None, values={},
                                 protection=state.snapshot() if state else None, execution=report), report.get("filled_at")
