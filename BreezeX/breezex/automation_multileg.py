"""Coordinated same-expiry option baskets in the local PAPER book."""
from collections.abc import Mapping
from copy import copy
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from decimal import Decimal
from math import gcd

from . import trading_calendar as calendar
from .automation_fno import Route, Contract
from .automation_hedge import DeltaHedge, HEDGE
from .automation_roll import RollPolicy
from .automation_protection import PremiumProtection, Protection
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


class _Incomplete(ValidationError):
    def __init__(self, reason, index, quantity):
        super().__init__(reason)
        self.index = index
        self.quantity = quantity


def _check_depth(client, orders, limit):
    """Require enough marketable whole lots at each paper IOC limit."""
    books = client._stream.depth.cached([order.tradingsymbol for order in orders], limit)
    now = calendar._now()
    used = {}
    for index, order in enumerate(orders):
        book = books.get(order.tradingsymbol)
        stamp = book.get("exchange_time") if book else None
        if (not isinstance(stamp, datetime) or stamp.utcoffset() is None
                or not 0 <= (now - stamp).total_seconds() <= limit):
            raise _Incomplete("DEPTH_UNAVAILABLE", index, None)
        buy = order.transaction_type == "BUY"
        side = "ask" if buy else "bid"
        # Overlapping strikes can consume the same side twice in a roll.
        key = order.tradingsymbol, side
        available = -used.get(key, 0)
        last = None
        for level in book["levels"]:
            price, qty = level.get(side), level.get(side + "_quantity")
            if level.get("status") == "crossed" or price is None or qty is None:
                break
            price = _price(price, order.tick_size, side)
            if last is not None and (price <= last if buy else price >= last):
                break
            if (price > order.price if buy else price < order.price):
                break
            available += qty
            last = price
            if available >= order.quantity:
                break
        available = max(0, available)
        available -= available % order.lot_size
        if available < order.quantity:
            raise _Incomplete("PARTIAL_LIQUIDITY" if available else "NO_LIQUIDITY", index, available)
        used[key] = used.get(key, 0) + order.quantity


def _commit(client, orders, entering, verify, closing_count=0):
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
    for index, order in enumerate(orders):
        client._order_safety.check(order)
        if entering and index >= closing_count:
            client._guard_trades(order, paper_book=staged)
        oid = staged.place(order, order.price)
        row = staged.orders[oid]
        trade = staged.journal[-1] if staged.journal and staged.journal[-1]["order_id"] == oid else None
        quantity = trade["quantity"] if trade else 0
        if (row["status"] != "FILLED" or quantity != order.quantity
                or row.get("filled_quantity", quantity) != order.quantity
                or row["order"] != order or len(staged.journal) != index + 1):
            raise _Incomplete("INCOMPLETE_FILL", index, row.get("filled_quantity", quantity))
        if not entering or index < closing_count:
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
    sequence: str | tuple = "BUY_FIRST"
    require_depth: bool = False
    premium_protection: PremiumProtection | None = None
    leg_rules: tuple = ()
    closed_pnl: Decimal = Decimal(0)
    hedge: DeltaHedge | None = None
    rolling: RollPolicy | None = None
    sizing = None

    def __post_init__(self):
        if type(self.require_depth) is not bool:
            raise ValidationError("require_depth must be boolean.")
        if isinstance(self.sequence, str) and self.sequence in ("BUY_FIRST", "AS_DEFINED"):
            return
        names = {leg.name for leg in self.legs}
        if (not isinstance(self.sequence, (list, tuple)) or len(self.sequence) != len(names)
                or not all(isinstance(key, str) for key in self.sequence) or set(self.sequence) != names):
            raise ValidationError("Choose BUY_FIRST, AS_DEFINED or list each leg name exactly once.")
        object.__setattr__(self, "sequence", tuple(self.sequence))

    def _sequence(self, entering):
        if self.sequence == "BUY_FIRST":
            first = "LONG" if entering else "SHORT"
            return tuple(leg.name for leg in sorted(self.legs, key=lambda leg: leg.direction != first))
        names = tuple(leg.name for leg in self.legs) if self.sequence == "AS_DEFINED" else self.sequence
        return names if entering else names[::-1]

    @property
    def entry_id(self):
        return self.active[0].entry_id if self.active else None

    def leg_name(self, name):
        if isinstance(name, str):
            for leg in self.legs:
                if leg.name.casefold() == name.casefold():
                    return leg.name
        raise ValidationError("Supply a configured basket leg name.")

    @property
    def leg_triggered(self):
        return any(rule.triggered for _, rule, _ in self.leg_rules)

    def leg_snapshot(self):
        directions = {leg.name: leg.direction for leg in self.legs}
        return {name: dict(rule.snapshot(), exit_scope=scope, direction=directions[name])
                for name, rule, scope in self.leg_rules}

    def _reset_legs(self):
        return tuple((name, rule.reset(), scope) for name, rule, scope in self.leg_rules)

    def snapshot(self):
        return dict(mode="PAPER", rolling=asdict(self.rolling) if self.rolling else None,
                    delta_hedge=self.hedge.snapshot() if self.hedge else None,
                    leg_protection=self.leg_snapshot(), closed_pnl=self.closed_pnl,
                    sequence=self.sequence, require_depth=self.require_depth,
                    premium_protection=self.premium_protection.snapshot() if self.premium_protection else None,
                    entry_sequence=self._sequence(True), exit_sequence=self._sequence(False),
                    legs={leg.name: asdict(leg) for leg in self.legs},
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
            if (not isinstance(stamp, datetime) or stamp.utcoffset() is None
                    or not 0 <= (now - stamp).total_seconds() <= limit):
                raise ValidationError(f"Missing or stale quote for {p.name}.")
            if event and event.get("is_closed") and stamp.replace(tzinfo=None) < event["candle_end"]:
                raise ValidationError(f"Quote precedes candle close for {p.name}.")
            increment = (self.client._stream.ticks.paper.orders[p.entry_id]["order"].tick_size
                         if p.entry_id else Decimal("0.01"))
            prices.append(_price(tick["ltp"], increment, "ltp"))
            stamps.append(stamp)
        return prices, max(stamps)

    @staticmethod
    def _net_points(positions, prices):
        if len({p.contract.lot_size for p in positions}) != 1:
            raise ValidationError("Premium protection requires matching contract lot sizes.")
        scale = gcd(*(abs(p.units) for p in positions))
        return sum(price * (p.units // scale) for p, price in zip(positions, prices, strict=True))

    def _orders(self, positions, prices, entering, closing_symbols=()):
        client = self.client
        book = client._stream.ticks.paper
        hedge = self.hedge
        orders = []
        for p, price in zip(positions, prices):
            symbol = p.contract.symbol
            if any(client.get_paper_order(oid)["status"] == "OPEN"
                   for oid in tuple(book.pending.get(symbol, ()))):
                raise ValidationError(f"Pending order for {p.name}.")
            net = book.open_costs.get((symbol, "NFO"), (0, None))[0]
            if entering and net and symbol not in closing_symbols:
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
        by_name = {p.name: order for p, order in zip(positions, orders)}
        sequence = tuple(name for name in self._sequence(entering) if name in by_name)
        if hedge and HEDGE in by_name:
            sequence += (HEDGE,)
        ordered = [by_name[name] for name in sequence]
        return sequence, ordered

    def _trade(self, positions, prices, entering, definition, event=None, guard=None, previous=None, exit_reason="SIGNAL"):
        client = self.client
        hedge = self.hedge
        if entering and hedge:
            hedge, units, spot = hedge.evaluate(self, definition, positions, prices, calendar._now())
            if units:
                extra = Position(HEDGE, hedge.contract, units)
                positions = (*positions, extra)
                prices = prices + self._marks((extra,), definition, event)[0]

        roll = self.rolling
        if entering and roll:
            anchor = roll.spot(client, definition, calendar._now())
        close_sequence, close_orders, close_prices = (), [], []
        if previous:
            close_prices, _ = previous._marks(previous.active, definition)
            close_sequence, close_orders = previous._orders(previous.active, close_prices, False)
        sequence, ordered = self._orders(positions, prices, entering, {o.tradingsymbol for o in close_orders})
        if entering and guard:
            exposure = sum(o.quantity * o.price for o in ordered) - sum(o.quantity * o.price for o in close_orders)
            guard(max(0, exposure), max(0, len(ordered) - len(close_orders)))
        ordered = close_orders + ordered
        execution_sequence = tuple("close_" + key for key in close_sequence) + sequence
        limit = min(5, definition.config.max_age_seconds)

        def verify():
            if self.require_depth:
                _check_depth(client, ordered, limit)
            # Guard checks can wait on a shared ledger. Discard the entire staged fill if data aged out.
            current, _ = self._marks(positions, definition, event)
            now = calendar._now()
            if entering and roll and roll.spot(client, definition, now) != anchor:
                raise ValidationError("ROLL_SPOT_CHANGED")
            if previous:
                old = previous.active[0].contract
                if (previous._marks(previous.active, definition)[0] != close_prices
                        or not calendar.is_market_open(now, "NFO", index_expiry=old.expiry if old.index else None)):
                    raise ValidationError("ROLL_QUOTES_CHANGED")
            if entering and hedge and hedge.spot(client, definition, now) != spot:
                raise ValidationError("Hedge spot changed during entry.")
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

        action = "ROLL" if previous else ("ENTRY" if entering else "EXIT")
        premium = self.premium_protection
        if premium:
            premium = premium.reset()
            if entering:
                options = [(p, price) for p, price in zip(positions, prices) if not hedge or p.name != HEDGE]
                premium = premium.start(self._net_points(*zip(*options)))
        rules = self._reset_legs()
        if entering and rules:
            signed = {p.name: price if p.units > 0 else -price for p, price in zip(positions, prices)}
            rules = tuple((name, rule.start(signed[name]), scope) for name, rule, scope in rules)
        staging = False
        try:
            if self.require_depth:
                _check_depth(client, ordered, limit)
            staging = True
            staged = _commit(client, ordered, entering, verify, len(close_orders))
        except _Incomplete as exc:
            failed = ordered[exc.index]
            return self, dict(action=action, status="BLOCKED", reason=str(exc),
                              execution_sequence=execution_sequence, failed_leg=execution_sequence[exc.index],
                              requested_quantity=failed.quantity, observed_quantity=exc.quantity,
                              filled_quantity=0, rollback=staging)
        # Keep positions and reports in declaration order, independent of fill order.
        by_leg = dict(zip(sequence, staged[len(close_orders):], strict=True))
        fills = [by_leg[p.name] for p in positions]
        active = tuple(replace(p, entry_id=r["order_id"], entry_price=r["fill_price"])
                       for p, r in zip(positions, fills)) if entering else ()
        policy = self.protection.reset() if self.protection else None
        if entering and policy:
            policy = replace(policy, entry=Decimal(0), peak=Decimal(0))
        legs = {p.name: dict(symbol=p.contract.symbol, order_id=r["order_id"],
                             side=r["order"].transaction_type, quantity=abs(p.units), fill_price=r["fill_price"])
                for p, r in zip(positions, fills)}
        report = dict(action=action, status="FILLED", legs=legs, execution_sequence=execution_sequence,
                      filled_at=max(r["filled_at"] for r in fills))
        if previous:
            report["closed_legs"] = {name: dict(symbol=r["order"].tradingsymbol, order_id=r["order_id"],
                quantity=r["order"].quantity, side=r["order"].transaction_type, fill_price=r["fill_price"])
                for name, r in zip(close_sequence, staged)}
            report["gross_pnl"] = previous._pnl(close_prices)
        realized = Decimal(0)
        if not entering:
            report["gross_pnl"] = sum((price - p.entry_price) * p.units
                                      for p, price in zip(positions, prices, strict=True))
            active = tuple(p for p in self.active if p.name not in by_leg)
            if active:
                realized = self.closed_pnl + report["gross_pnl"]
                policy, premium = self.protection, self.premium_protection
                rules = tuple((name, rule.reset() if name in by_leg else rule, scope)
                              for name, rule, scope in self.leg_rules)
                report["remaining_legs"] = tuple(p.name for p in active)
        if hedge:
            if entering:
                hedge = replace(hedge, units=units, last_fill=report["filled_at"] if units else None)
            elif not active:
                hedge = hedge.reset()
            else:
                hedge = replace(hedge, option_delta=None)
            report["delta_hedge"] = hedge.snapshot()
        if roll and entering:
            roll = replace(roll, anchor=anchor, count=roll.count + int(previous is not None),
                           last_roll=report["filled_at"] if previous else None)
        elif roll and not active:
            roll = roll.reset(exit_reason)
        result = replace(self, active=active, hedge=hedge, rolling=roll, protection=policy, premium_protection=premium,
                         leg_rules=rules, closed_pnl=realized)
        source = result if entering else self
        if source.premium_protection:
            report["premium_protection"] = source.premium_protection.snapshot()
        if source.leg_rules:
            report["leg_protection"] = source.leg_snapshot()
        return result, report

    def _pnl(self, prices):
        return self.closed_pnl + (self.hedge.realized if self.hedge else 0) + sum((price - p.entry_price) * p.units
                                     for p, price in zip(self.active, prices, strict=True))

    def _observe_legs(self, marks):
        rules = []
        for name, rule, scope in self.leg_rules:
            if name in marks:
                position, price, stamp = marks[name]
                rule = rule.observe(price if position.units > 0 else -price, stamp, prefix="LEG")
            rules.append((name, rule, scope))
        return tuple(rules)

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
                now = calendar._now()
                reason = reentry.snapshot(now)["blocked_reason"]
                policy = self.rolling
                if (not reason and policy and policy.adjustments and reentry.last_exit
                        and reentry.last_exit.date() == now.date()
                        and policy.last_exit_reason not in policy.reentry_after):
                    reason = "REENTRY_EXIT_REASON"
                if reason:
                    return self, dict(action=action, status="SKIPPED", reason=reason)
            try:
                if not event["is_closed"]:
                    source = client.get_cached_tick(definition.symbol, max_age_seconds=definition.config.max_age_seconds)
                    if not source or (source["last_trade_time"], source["ltp"]) != (event["last_trade_time"], event["ltp"]):
                        raise ValidationError("Underlying tick changed.")
                positions = self.resolve(definition, event.get("ltp"), event["candle_end"])
                prices, _ = self._marks(positions, definition, event)
                return self._trade(positions, prices, entering, definition, event, guard)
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
                premium = self.premium_protection.reset() if self.premium_protection else None
                return replace(self, active=(), protection=policy, premium_protection=premium,
                               leg_rules=self._reset_legs(), closed_pnl=Decimal(0),
                               hedge=self.hedge.reset() if self.hedge else None,
                               rolling=self.rolling.reset("MANUAL") if self.rolling else None), None, closed
            contract = self.active[0].contract
            # If every option was manually closed, do not leave an owned future behind.
            orphan = self.hedge and self.hedge.units and all(
                (p.contract.symbol, "NFO") not in book.open_costs for p in self.active if p.name != HEDGE)
            if orphan:
                future = next(p for p in self.active if p.name == HEDGE)
                remaining = replace(self, active=(future,))
                try:
                    prices, stamp = self._marks((future,), definition)
                    updated, report = remaining._trade((future,), prices, False, definition, exit_reason="MANUAL")
                except BreezeXError as exc:
                    updated, report = self, dict(action="EXIT", status="BLOCKED", reason=str(exc))
                return updated, dict(name=definition.name, symbol=definition.symbol,
                                    timeframe=definition.config.timeframe, trigger="DELTA_HEDGE",
                                    signal="SELL", reason="OPTIONS_CLOSED", is_closed=False,
                                    candle_end=None, values={}, execution=report), report.get("filled_at")
            if (not self.protection and not self.premium_protection and not self.leg_rules and not risk) or not calendar.is_market_open(
                    calendar._now(), "NFO", index_expiry=contract.expiry if contract.index else None):
                return self, None, None
            marks = {}
            for p in self.active:
                try:
                    values, stamp = self._marks((p,), definition)
                except BreezeXError:
                    continue
                marks[p.name] = (p, values[0], stamp)
            rules = self._observe_legs(marks)
            triggered = {name: rule.triggered for name, rule, _ in rules if rule.triggered}
            state, premium, pnl = self.protection, self.premium_protection, None
            if len(marks) == len(self.active):
                prices = [price for _, price, _ in marks.values()]
                stamp = max(t for _, _, t in marks.values())
                pnl = self._pnl(prices)
                if state:
                    state = state.observe(pnl, stamp)
                if premium:
                    scale = contract.lot_size * gcd(*(leg.route.lots for leg in self.legs))
                    option_pnl = self.closed_pnl + sum((price - p.entry_price) * p.units
                        for p, price, _ in marks.values() if not self.hedge or p.name != HEDGE)
                    premium = premium.observe(premium.entry + option_pnl / scale, stamp)
            updated = replace(self, protection=state, premium_protection=premium, leg_rules=rules)
            reason = risk or (state and state.triggered) or (premium and premium.triggered)
            if not reason and not triggered:
                return updated, None, None
            full = reason or any(scope == "BASKET" and name in triggered for name, _, scope in rules)
            if not reason:
                reason = "LEG_STOPLOSS" if "LEG_STOPLOSS" in triggered.values() else "LEG_TARGET"
            if self.hedge and all(p.name == HEDGE or p.name in triggered for p in self.active):
                full = True
            positions = tuple(p for p in self.active if full or p.name in triggered)
            if any(p.name not in marks for p in positions):
                return updated, None, None
            prices = [marks[p.name][1] for p in positions]
            stamp = max(marks[p.name][2] for p in positions)
            try:
                updated, report = updated._trade(positions, prices, False, definition, exit_reason="RISK" if risk else reason)
            except BreezeXError as exc:
                report = dict(action="EXIT", status="BLOCKED", reason=str(exc))
            if triggered:
                report["triggered_legs"] = triggered
            closed = None if updated.active else report.get("filled_at")
            return updated, dict(name=definition.name, symbol=definition.symbol, timeframe=definition.config.timeframe,
                                 signal="SELL", trigger="RISK" if risk else "PROTECTION", reason=reason, gross_pnl=pnl,
                                 triggered_legs=triggered, leg_protection=replace(self, leg_rules=rules).leg_snapshot(),
                                 premium_protection=premium.snapshot() if premium else None,
                                 last_trade_time=stamp, is_closed=False, candle_end=None, values={},
                                 protection=state.snapshot() if state else None, execution=report), closed

    def roll(self, definition, reentry, guard):
        client = self.client
        with client._mode_lock, client._stream.ticks.condition:
            if client.get_trading_mode() != "PAPER":
                raise ValidationError("Automatic rolling requires PAPER mode.")
            reason = "ROLL_CHECK"
            try:
                now = calendar._now()
                proposal = self.rolling.proposal(self, definition, now)
                if not proposal:
                    return self, None, None
                reason, candidate, positions, spot = proposal
                blocked = reentry.snapshot(now)["blocked_reason"]
                if blocked:
                    raise ValidationError(blocked)
                prices, _ = candidate._marks(positions, definition)
                if self.rolling.spot(client, definition, calendar._now()) != spot:
                    raise ValidationError("ROLL_SPOT_CHANGED")
                updated, report = candidate._trade(positions, prices, True, definition,
                                                   guard=guard, previous=self)
                return (updated if report["status"] == "FILLED" else self), report, reason
            except BreezeXError as exc:
                return self, dict(action="ROLL", status="BLOCKED", reason=str(exc)), reason

    def rebalance(self, definition, guard):
        """Adjust only the futures difference, after signal and protection checks."""
        client = self.client
        with client._mode_lock, client._stream.ticks.condition:
            if client.get_trading_mode() != "PAPER":
                raise ValidationError("Delta hedging requires PAPER mode.")
            now = calendar._now()
            hedge = self.hedge
            contract = hedge.contract
            if not calendar.is_market_open(now, "NFO", index_expiry=contract.expiry if contract.index else None):
                return self, None
            try:
                book = client._stream.ticks.paper
                options = tuple(p for p in self.active if p.name != HEDGE)
                symbol = contract.symbol
                for p in self.active:
                    key = (p.contract.symbol, "NFO")
                    last = next((r for r in reversed(book.journal)
                                 if (r["tradingsymbol"], r["exchange"]) == key), None)
                    if (book.open_costs.get(key, (0,))[0] != p.units or not last
                            or last["order_id"] != p.entry_id or book.pending.get(key[0])):
                        raise ValidationError("POSITION_CHANGED")
                if book.open_costs.get((symbol, "NFO"), (0,))[0] != hedge.units or book.pending.get(symbol):
                    raise ValidationError("HEDGE_POSITION_CONFLICT")
                prices, _ = self._marks(options, definition)
                hedge, desired, spot = hedge.evaluate(self, definition, options, prices, now)
                delta = desired - hedge.units
                if not delta:
                    return replace(self, hedge=hedge), None
                future = Position(HEDGE, contract, desired)
                price = self._marks((future,), definition)[0][0]
                opening = not hedge.units or delta * hedge.units > 0 or desired * hedge.units < 0
                if opening:
                    guard(max(0, abs(desired) - abs(hedge.units)) * price, int(not hedge.units))
                order = client.validate_order(symbol, exchange="NFO", transaction_type="BUY" if delta > 0 else "SELL",
                                              quantity=abs(delta), order_type="LIMIT", validity="IOC",
                                              price=price, require_market_open=True)
                if order.trading_mode != "PAPER" or order.lot_size != contract.lot_size:
                    raise ValidationError("Hedge lot size or mode changed.")
                limit = min(5, definition.config.max_age_seconds)

                def verify():
                    if self.require_depth:
                        _check_depth(client, [order], limit)
                    stamp = calendar._now()
                    if (self._marks((*options, future), definition)[0] != prices + [price]
                            or hedge.spot(client, definition, stamp) != spot
                            or not calendar.is_market_open(stamp, "NFO",
                                                          index_expiry=contract.expiry if contract.index else None)):
                        raise ValidationError("HEDGE_QUOTES_CHANGED")

                fill = _commit(client, [order], opening, verify)[0]
            except BreezeXError as exc:
                return replace(self, hedge=hedge), dict(action="HEDGE", status="BLOCKED",
                                                       reason=str(exc), delta_hedge=hedge.snapshot())
            hedge = replace(hedge, units=desired, last_fill=fill["filled_at"],
                            realized=hedge.realized + book.journal[-1]["realized_pnl"])
            if desired:
                basis = book.open_costs[symbol, "NFO"][1]
                future = replace(future, entry_id=fill["order_id"], entry_price=basis)
                options = (*options, future)
            report = dict(action="HEDGE", status="FILLED", order_id=fill["order_id"], quantity=abs(delta),
                          side=order.transaction_type, symbol=symbol, fill_price=price, filled_at=fill["filled_at"],
                          delta_hedge=hedge.snapshot())
            return replace(self, active=options, hedge=hedge), report
