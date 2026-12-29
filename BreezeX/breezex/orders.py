"""Order validation and explicit paper or live placement."""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, localcontext
from numbers import Integral, Real
from time import monotonic

from . import api, placement, requests, trading_calendar as calendar
from .exceptions import InvalidInstrumentMasterError, NetworkError, OrderOutcomeUnknown, StaleQuoteError, ValidationError
from .exceptions import BatchCancellationError, BreezeXError
from .order_tracking import _broker_snapshot
from .instrument_frame import _frame
from .symbol_mapper import normalize


@dataclass(frozen=True, slots=True)
class OrderPreview:
    tradingsymbol: str
    stock_code: str
    exchange: str
    product_type: str
    transaction_type: str
    quantity: int
    order_type: str
    price: Decimal
    trigger_price: Decimal | None
    validity: str
    lot_size: int
    tick_size: Decimal
    expiry: date | None
    strike: Decimal | None
    right: str | None
    checked_at: datetime
    market_open: bool
    trading_mode: str = "PAPER"


def _choice(value, field, allowed):
    label = value.strip().upper() if isinstance(value, str) else ""
    if label not in allowed:
        raise ValidationError(f"Use {', '.join(allowed)} for {field}.")
    return label


def _price(value, tick, field):
    if (isinstance(value, bool) or not isinstance(value, (str, Real, Decimal))
            or isinstance(value, str) and ("_" in value or not value.isascii())):
        raise ValidationError(f"Invalid {field}.")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValidationError(f"Invalid {field}.") from None
    if not amount.is_finite() or amount <= 0 or not -2 <= amount.adjusted() <= 15:
        raise ValidationError(f"Use a positive finite rupee amount for {field}.")
    numerator, denominator = amount.as_integer_ratio()
    step, scale = tick.as_integer_ratio()
    if (numerator * scale) % (denominator * step):
        raise ValidationError(f"{field} must be a multiple of {tick}.")
    return amount


class OrderMixin:
    def get_trading_mode(self):
        """Return this client's current trading mode."""
        with self._mode_lock:
            return self._trading_mode

    def set_trading_mode(self, mode, *, confirm_live=False):
        """Select PAPER or LIVE. Live placement also needs per-order confirmation."""
        selected = _choice(mode, "mode", ("PAPER", "LIVE"))
        if type(confirm_live) is not bool:
            raise ValidationError("confirm_live must be boolean.")
        if selected == "LIVE" and not confirm_live:
            raise ValidationError("Selecting LIVE requires confirm_live=True.")
        with self._mode_lock:
            if self._trading_mode != selected:
                self._cancel_timer()
                self._mode_generation += 1
            self._trading_mode = selected
            return selected

    def validate_order(self, tradingsymbol, *, exchange, transaction_type, quantity,
                       order_type, price, product_type=None, trigger_price=None,
                       validity="DAY", require_market_open=False):
        """Return an immutable local preview. This never submits an order."""
        mode = self.get_trading_mode()
        name = normalize(tradingsymbol)
        exchange = _choice(exchange, "exchange", ("NSE", "NFO"))
        action = _choice(transaction_type, "transaction_type", ("BUY", "SELL"))
        kind = _choice(order_type, "order_type", ("LIMIT", "STOPLOSS", "SL"))
        if kind == "SL":
            kind = "STOPLOSS"
        validity = _choice(validity, "validity", ("DAY", "IOC"))
        if type(require_market_open) is not bool:
            raise ValidationError("require_market_open must be boolean.")
        if isinstance(quantity, bool) or not isinstance(quantity, Integral) or quantity <= 0:
            raise ValidationError("Quantity must be a positive integer in units.")
        if not self.get_instrument_status()["fresh"]:
            raise InvalidInstrumentMasterError("Refresh the instrument master before validating orders.")
        frame = _frame(self._instrument_dir)
        rows = frame[(frame.exchange == exchange) & (frame.trading_symbol == name)]
        if exchange == "NSE":
            rows = rows[rows.series == "EQ"]
        if len(rows) != 1:
            raise ValidationError("Use one listed NSE EQ symbol or a dated NFO symbol on its exchange.")
        row = rows.iloc[0]
        product = {"EQUITY": "CASH", "FUTURE": "FUTURES", "OPTION": "OPTIONS"}[row.instrument_type]
        if product_type is not None:
            provided = _choice(product_type, "product_type", ("CASH", "DELIVERY", "FUTURES", "OPTIONS"))
            if ("CASH" if provided == "DELIVERY" else provided) != product:
                raise ValidationError("Product does not match the listed instrument.")
        lot, tick = int(row.lot_size), Decimal(str(row.tick_size))
        if lot <= 0 or not tick.is_finite() or tick <= 0 or not row.stock_code:
            raise InvalidInstrumentMasterError("Cannot verify stock code, lot size or tick size.")
        if int(quantity) % lot:
            raise ValidationError(f"Quantity must be a multiple of {lot} units.")
        limit = _price(price, tick, "price")
        if kind == "LIMIT":
            if trigger_price is not None:
                raise ValidationError("LIMIT orders cannot include a trigger.")
            trigger = None
        else:
            if validity != "DAY":
                raise ValidationError("Only DAY stop-limit previews are supported.")
            trigger = _price(trigger_price, tick, "trigger_price")
            if (action == "BUY" and limit < trigger) or (action == "SELL" and limit > trigger):
                raise ValidationError("BUY limit must be at or above trigger, SELL at or below.")
        now = calendar._now()
        expiry = row.expiry.date() if exchange == "NFO" else None
        index_expiry = expiry if row.instrument_name.endswith("IDX") else None
        if expiry and (expiry < now.date() or
                       (expiry == now.date() and now.time() >= calendar.session_close(expiry, "NFO", index_expiry))):
            raise ValidationError("Contract has expired.")
        opened = calendar.is_market_open(now, exchange, index_expiry=index_expiry)
        if (require_market_open or mode == "LIVE") and not opened:
            raise ValidationError("Outside the scheduled continuous trading session.")
        option = product == "OPTIONS"
        return OrderPreview(name, row.stock_code, exchange, product, action, int(quantity),
                            kind, limit, trigger, validity, lot, tick, expiry,
                            Decimal(str(row.strike_price)) if option else None,
                            row.option_type if option else None, now, opened, mode)

    def place_target_order(self, tradingsymbol, *, exchange, transaction_type, quantity,
                           target_price=None, price=None, product_type=None, validity="DAY",
                           confirm_live=False, paper_price=None, idempotency_key=None):
        """Place a standalone limit order at the target. Supply target_price or price.

        SELL accepts the target or higher, BUY the target or lower. No position
        is checked and no other order is cancelled when this order fills.
        """
        if (target_price is None) == (price is None):
            raise ValidationError("Supply exactly one of target_price or price.")
        return self.place_order(
            tradingsymbol, exchange=exchange, transaction_type=transaction_type,
            quantity=quantity, order_type="LIMIT", price=target_price if price is None else price,
            product_type=product_type, validity=validity, confirm_live=confirm_live,
            paper_price=paper_price, idempotency_key=idempotency_key,
        )

    def place_stoploss_order(self, tradingsymbol, *, exchange, transaction_type, quantity,
                             trigger_price, price, product_type=None, validity="DAY",
                             confirm_live=False, paper_price=None, idempotency_key=None):
        """Submit a DAY stop-limit. Supply the order side and an explicit limit price.

        SELL triggers at or below trigger_price and requires price <= trigger_price.
        BUY triggers at or above trigger_price and requires price >= trigger_price.
        The order is independent of any position and may remain unfilled.
        """
        return self.place_order(
            tradingsymbol, exchange=exchange, transaction_type=transaction_type,
            quantity=quantity, order_type="STOPLOSS", price=price, trigger_price=trigger_price,
            product_type=product_type, validity=validity, confirm_live=confirm_live,
            paper_price=paper_price, idempotency_key=idempotency_key,
        )

    def place_order(self, tradingsymbol, *, exchange, transaction_type, quantity,
                    order_type, price, product_type=None, trigger_price=None,
                    validity="DAY", confirm_live=False, paper_price=None, idempotency_key=None,
                    _automation_check=None):
        """Return a paper or broker order ID. Acknowledgement does not imply a fill."""
        with self._mode_lock:
            mode, state = self._trading_mode, self._session
            generation = self._mode_generation
        if type(confirm_live) is not bool or confirm_live != (mode == "LIVE"):
            raise ValidationError("confirm_live must be True for LIVE orders and False for PAPER.")
        if mode == "LIVE" and paper_price is not None:
            raise ValidationError("paper_price is available only in PAPER mode.")

        def validated():
            if self._session is not state or self._mode_generation != generation:
                raise ValidationError("Session or trading mode changed during placement.")
            return self.validate_order(tradingsymbol, exchange=exchange, transaction_type=transaction_type,
                                       quantity=quantity, order_type=order_type, price=price,
                                       product_type=product_type, trigger_price=trigger_price, validity=validity)

        with self._mode_lock:
            order = validated()
            previous = self._order_safety.check(order, idempotency_key)
            if previous is not None:
                return previous
            self._entry_guard(mode)
            if mode == "PAPER":
                router = self._stream.ticks
                with router.condition:
                    reference = self._reference_price(order, paper_price)
                    self._guard_daily(mode)
                    self._guard_trades(order)
                    key = router.paper.place(order, reference)
                    self._order_safety.record(order, key, idempotency_key)
                    return key

        # Login is read-only. Never repeat the POST, even on a transport error.
        with state.lock:
            # A concurrent submission may have finished while waiting for this session.
            with self._mode_lock:
                if self._session is not state or self._mode_generation != generation:
                    raise ValidationError("Session or trading mode changed during placement.")
                previous = self._order_safety.check(order, idempotency_key)
                if previous is not None:
                    return previous
            try:
                api.session_key(state)
            except OSError:
                raise NetworkError("Login failed before placement.") from None
            daily_snapshot = self._daily_preflight(state)
            trade_snapshot = self._trade_preflight(state)
            requests.budget.acquire()
            with self._mode_lock:
                order = validated()
                # Validate the final normalized request immediately before writing.
                previous = self._order_safety.check(order, idempotency_key)
                if previous is not None:
                    return previous
                self._guard_daily(mode, daily_snapshot)
                self._guard_trades(order, trade_snapshot)
                self._entry_guard(mode)
                if _automation_check is not None:
                    _automation_check(order)
                try:
                    key = placement.submit(state, order)
                except (OrderOutcomeUnknown, KeyboardInterrupt, SystemExit):
                    self._order_safety.record(order, None, idempotency_key)
                    raise
                self._order_safety.record(order, key, idempotency_key)
                state.order_exchanges[key] = order.exchange
                state.live_orders[key] = order
                return key

    def get_paper_order(self, order_id):
        """Return a copy of a simulated order from this client only."""
        router = self._stream.ticks
        with router.condition:
            if not isinstance(order_id, str) or order_id not in router.paper.orders:
                raise ValidationError("Unknown paper order ID.")
            record = router.paper.orders[order_id]
            if record["status"] == "OPEN" and calendar._now().date() > record["order"].checked_at.date():
                router.paper.close(order_id, "EXPIRED")
            return record.copy()

    def _reference_price(self, order, paper_price):
        if paper_price is not None:
            return _price(paper_price, order.tick_size, "paper_price")
        tick = self.get_cached_tick(order.tradingsymbol, max_age_seconds=5)
        return self._stream.ticks.paper.fresh_price(tick, calendar._now())

    def modify_order(self, order_id, *, quantity=None, price=None, trigger_price=None,
                     order_type=None, validity=None, confirm_live=False, paper_price=None):
        """Amend an open order from this client. Quantity is total units."""
        return self._amend_order(order_id, quantity=quantity, price=price, trigger_price=trigger_price,
                                 order_type=order_type, validity=validity, confirm_live=confirm_live,
                                 paper_price=paper_price)

    def trailing_stoploss(self, order_id, *, trail_amount, step=None, confirm_live=False, paper_price=None):
        """Tighten an existing stop-limit once. Return the ID on change or None on no improvement.

        Amount and minimum step are rupees per unit. The default step is one tick.
        Subscribe to the order's quote or provide a synthetic price in PAPER.
        """
        return self._amend_order(order_id, trail=(trail_amount, step), confirm_live=confirm_live,
                                 paper_price=paper_price)

    def _trail_prices(self, old, trail, paper_price):
        if old.order_type != "STOPLOSS" or old.trigger_price is None:
            raise ValidationError("Trailing requires an existing stop-limit order.")
        amount, step = trail
        distance = _price(amount, old.tick_size, "trail_amount")
        minimum = old.tick_size if step is None else _price(step, old.tick_size, "step")
        reference = self._reference_price(old, paper_price)
        if reference is None:
            raise StaleQuoteError("Trailing requires a fresh subscribed quote and trade timestamp.")
        reference = _price(reference, old.tick_size, "reference price")
        direction = 1 if old.transaction_type == "SELL" else -1
        with localcontext() as context:
            context.prec = 40
            if direction * (reference - old.trigger_price) <= 0:
                raise ValidationError("Price reached the current trigger. Check order status before trailing.")
            trigger = reference - direction * distance
            change = trigger - old.trigger_price
            if direction * change < minimum:
                return None
            return trigger, old.price + change

    def _amend_order(self, order_id, *, quantity=None, price=None, trigger_price=None,
                     order_type=None, validity=None, confirm_live=False, paper_price=None, trail=None):
        if not isinstance(order_id, str) or not order_id:
            raise ValidationError("Supply an order ID.")
        with self._mode_lock:
            state, mode, generation = self._session, self._trading_mode, self._mode_generation
        if type(confirm_live) is not bool or confirm_live != (mode == "LIVE"):
            raise ValidationError("Confirm each LIVE modification with confirm_live=True only in LIVE mode.")
        if mode == "LIVE" and paper_price is not None:
            raise ValidationError("paper_price is available only in PAPER mode.")

        def amended(old):
            if self._session is not state or self._mode_generation != generation:
                raise ValidationError("Session or mode changed during modification.")
            kind = old.order_type if order_type is None else _choice(order_type, "order_type",
                                                                     ("LIMIT", "SL", "STOPLOSS"))
            trigger = trigger_price
            if trigger is None and kind != "LIMIT":
                trigger = old.trigger_price
            limit = old.price if price is None else price
            if trail is not None:
                prices = self._trail_prices(old, trail, paper_price)
                if prices is None:
                    return None
                trigger, limit = prices
            new = self.validate_order(
                old.tradingsymbol, exchange=old.exchange, product_type=old.product_type,
                transaction_type=old.transaction_type, quantity=old.quantity if quantity is None else quantity,
                price=limit, trigger_price=trigger, order_type=kind,
                validity=old.validity if validity is None else validity)
            if new.stock_code != old.stock_code or new.checked_at.date() != old.checked_at.date():
                raise ValidationError("Instrument or trading date changed.")
            fields = ("price", "quantity", "trigger_price", "order_type", "validity")
            if all(getattr(new, field) == getattr(old, field) for field in fields):
                raise ValidationError("Supply at least one changed order field.")
            return new

        if mode == "PAPER":
            router = self._stream.ticks
            with self._mode_lock, router.condition:
                record = self.get_paper_order(order_id)
                if record["status"] != "OPEN":
                    raise ValidationError("Only OPEN paper orders can be modified.")
                old = record["order"]
                if trail is not None and record["triggered"]:
                    raise ValidationError("Cannot trail an activated stop.")
                new = amended(old)
                if new is None:
                    return None
                if record.get("is_exit") and new.quantity > old.quantity:
                    raise ValidationError("Cannot increase an exit quantity. Recheck the position.")
                if record["triggered"] and new.trigger_price != old.trigger_price:
                    raise ValidationError("Cannot change an activated stop trigger.")
                reference = self._reference_price(new, paper_price)
                if not record.get("is_exit"):
                    self._entry_guard(mode)
                    self._guard_daily(mode)
                return router.paper.modify(order_id, new, reference)

        with state.lock:
            old = state.live_orders.get(order_id)
            if old is None:
                raise ValidationError("Use a live order placed in this session.")
            with self._mode_lock:
                if amended(old) is None:
                    return None
            is_exit = state.exit_requests.get(old.tradingsymbol) == order_id
            daily_snapshot = None if is_exit else self._daily_preflight(state)
            rows = api.call(state, api.query, "order", exchange_code=old.exchange, order_id=order_id)["data"]
            checked = monotonic()
            placement.verify_open(rows, order_id, old)
            requests.budget.acquire()
            with self._mode_lock:
                new = amended(old)
                if new is None:
                    return None
                if state.exit_requests.get(old.tradingsymbol) == order_id and new.quantity > old.quantity:
                    raise ValidationError("Cannot increase an exit quantity. Recheck the position.")
                if monotonic() - checked > 5:
                    raise ValidationError("Order detail check expired while waiting for request capacity.")
                if not is_exit:
                    self._entry_guard(mode)
                    self._guard_daily(mode, daily_snapshot)
                try:
                    key = placement.submit(state, new, order_id=order_id)
                    if key != order_id:
                        raise OrderOutcomeUnknown("Unexpected order ID. Reconcile with the broker.")
                except (OrderOutcomeUnknown, KeyboardInterrupt, SystemExit):
                    del state.live_orders[order_id]
                    raise
                state.live_orders[key] = new
                return key

    def cancel_order(self, order_id, *, confirm_live=False):
        """Cancel an open paper order or request cancellation of a live remainder."""
        if not isinstance(order_id, str) or not order_id:
            raise ValidationError("Supply an order ID.")
        with self._mode_lock:
            state, mode, generation = self._session, self._trading_mode, self._mode_generation
            if type(confirm_live) is not bool or confirm_live != (mode == "LIVE"):
                raise ValidationError("Confirm each LIVE cancellation with confirm_live=True only in LIVE mode.")
            if mode == "PAPER":
                router = self._stream.ticks
                with router.condition:
                    if self.get_paper_order(order_id)["status"] != "OPEN":
                        raise ValidationError("Only OPEN paper orders can be cancelled.")
                    router.paper.close(order_id, "CANCELLED")
                    return order_id

        with state.lock:
            return self._cancel_live(state, generation, order_id)

    def cancel_all_orders(self, *, exchange=None, tradingsymbol=None, confirm_live=False):
        """Cancel this client's pending orders in scope. Return acknowledged IDs.

        Includes protective stops and targets. Live scope is the current login
        session. A partial failure raises BatchCancellationError.
        """
        segment = None if exchange is None else _choice(exchange, "exchange", ("NSE", "NFO"))
        name = None if tradingsymbol is None else normalize(tradingsymbol)

        def matches(order):
            return ((segment is None or order.exchange == segment)
                    and (name is None or order.tradingsymbol == name))

        with self._mode_lock:
            state, mode, generation = self._session, self._trading_mode, self._mode_generation
            if type(confirm_live) is not bool or confirm_live != (mode == "LIVE"):
                raise ValidationError("Confirm a LIVE cancellation batch with confirm_live=True only in LIVE mode.")
            if mode == "PAPER":
                router = self._stream.ticks
                with router.condition:
                    book = router.paper
                    keys = [key for key, record in book.orders.items()
                            if record["status"] == "OPEN" and matches(record["order"])
                            and self.get_paper_order(key)["status"] == "OPEN"]
                    for key in keys:
                        book.close(key, "CANCELLED")
                    return keys

        acknowledged = []
        with state.lock:
            keys = [key for key, order in state.live_orders.items() if matches(order)]
            for index, key in enumerate(keys):
                try:
                    placement.wait_for_write_capacity()
                    result = self._cancel_live(state, generation, key, skip_terminal=True)
                except BreezeXError as error:
                    if acknowledged:
                        raise BatchCancellationError(acknowledged, key, keys[index+1:], error) from error
                    raise
                if result is not None:
                    acknowledged.append(result)
        return acknowledged

    def _cancel_live(self, state, generation, order_id, *, skip_terminal=False):
        """Caller holds state.lock. Check the session before the read and again before the write."""
        with self._mode_lock:
            if self._session is not state or self._mode_generation != generation:
                raise ValidationError("Session or mode changed during cancellation.")
        order = state.live_orders.get(order_id)
        if order is None:
            raise ValidationError("Use a live order placed in this session.")
        rows = api.call(state, api.query, "order", exchange_code=order.exchange, order_id=order_id)["data"]
        checked = monotonic()
        if skip_terminal and _broker_snapshot(rows, order_id, order.exchange)["is_terminal"]:
            del state.live_orders[order_id]
            return None
        placement.verify_open(rows, order_id, order, cancelling=True)
        requests.budget.acquire()
        with self._mode_lock:
            if self._session is not state or self._mode_generation != generation:
                raise ValidationError("Session or mode changed during cancellation.")
            if monotonic() - checked > 5:
                raise ValidationError("Order detail check expired while waiting for request capacity.")
            try:
                key = placement.cancel(state, order_id, order.exchange)
                if key != order_id:
                    raise OrderOutcomeUnknown("Unexpected cancellation ID. Reconcile with the broker.")
            except (OrderOutcomeUnknown, KeyboardInterrupt, SystemExit):
                del state.live_orders[order_id]
                raise
            del state.live_orders[order_id]
            return key
