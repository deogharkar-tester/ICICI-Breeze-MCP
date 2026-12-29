"""Explicit limit exits against net paper fills or verified portfolio positions."""
from collections.abc import Mapping
from time import monotonic

from . import api, placement, requests, trading_calendar as calendar
from .exceptions import (BatchExitError, BreezeXError, InvalidResponseError,
                         OrderOutcomeUnknown, ValidationError)
from .instrument_frame import _frame
from .order_tracking import _broker_snapshot
from .portfolio import _contract, _exchange, _live_positions, _paper_positions
from .symbol_mapper import normalize


def _prices(values):
    if not isinstance(values, Mapping):
        raise ValidationError("Use a mapping of trading symbols to prices.")
    result = {normalize(name): value for name, value in values.items()}
    if len(result) != len(values):
        raise ValidationError("Duplicate trading symbol in price mapping.")
    return result


def _check_pending(client, state, order):
    now = calendar._now()
    rows = api.call(state, api.orders, order.exchange, now.replace(hour=0, minute=0, second=0, microsecond=0), now)["data"]
    if not isinstance(rows, list):
        raise InvalidResponseError("Cannot verify open orders.")
    for row in rows:
        if not isinstance(row, dict) or not row.get("stock_code"):
            raise InvalidResponseError("Incomplete order book.")
        if str(row["stock_code"]).upper() != order.stock_code:
            continue
        status = str(row.get("status", "")).upper()
        if status not in ("EXECUTED", "FILLED", "CANCELLED", "CANCELED", "REJECTED", "EXPIRED",
                          "PARTIALLY EXECUTED AND CANCELLED", "PARTIALLY EXECUTED AND EXPIRED"):
            if order.exchange == "NFO" and _contract(_frame(client._instrument_dir), row, "NFO") != order.tradingsymbol:
                continue
            raise ValidationError("Resolve pending orders for this instrument before exiting.")


class ExitMixin:
    def exit_position(self, tradingsymbol, *, price, exchange=None, quantity=None,
                      validity="DAY", confirm_live=False, paper_price=None, _automation_check=None):
        """Submit an opposing limit for all or part of one open position."""
        name = normalize(tradingsymbol)
        prices = {} if paper_price is None else {name: paper_price}
        return self._exit({name: price}, exchange, quantity, validity, confirm_live, prices, name, _automation_check)[name]

    def exit_all_positions(self, prices, *, exchange=None, validity="DAY", confirm_live=False,
                           paper_prices=None):
        """Submit one limit per open position in scope. Return symbol to order ID."""
        return self._exit(_prices(prices), exchange, None, validity, confirm_live,
                          {} if paper_prices is None else _prices(paper_prices), None)

    def _exit(self, prices, exchange, quantity, validity, confirm_live, references, single, automation_check=None):
        segment = _exchange(exchange) if exchange is not None else None
        with self._mode_lock:
            state, mode, generation = self._session, self._trading_mode, self._mode_generation
        if type(confirm_live) is not bool or confirm_live != (mode == "LIVE"):
            raise ValidationError("Confirm LIVE exits only with confirm_live=True.")
        if references.keys() - prices.keys() or (mode == "LIVE" and references):
            raise ValidationError("Invalid paper price mapping for exit.")

        def guard():
            if self._session is not state or generation != self._mode_generation:
                raise ValidationError("Session or trading mode changed during exit.")

        def plan(positions):
            selected = [(name, ex, net) for (name, ex), net in positions.items()
                        if (not segment or segment == ex) and (not single or name == single)]
            if len(selected) != len(prices) or {x[0] for x in selected} != prices.keys():
                raise ValidationError("Supply one limit for each open position in scope. Check symbol and exchange.")
            orders = []
            for name, ex, net in selected:
                order = self.validate_order(name, exchange=ex, transaction_type="SELL" if net > 0 else "BUY",
                                            quantity=abs(net) if quantity is None else quantity, price=prices[name],
                                            validity=validity, order_type="LIMIT")
                if order.quantity > abs(net):
                    raise ValidationError("Exit exceeds the open quantity.")
                self._order_safety.check(order)
                orders.append(order)
            return orders

        if mode == "PAPER":
            router = self._stream.ticks
            with self._mode_lock, router.condition:
                guard()
                book = router.paper
                orders = plan(_paper_positions(book))
                ready = []
                for order in orders:
                    name = order.tradingsymbol
                    for key in tuple(book.pending.get(name, ())):
                        if self.get_paper_order(key)["status"] == "OPEN":
                            raise ValidationError("Resolve pending paper orders before exiting.")
                    ready.append((order, self._reference_price(order, references.get(name))))
                submitted = {}
                for order, reference in ready:
                    oid = book.place(order, reference)
                    self._order_safety.record(order, oid)
                    book.orders[oid]["is_exit"] = True
                    submitted[order.tradingsymbol] = oid
                return submitted

        submitted = {}
        with state.lock:
            initial = _live_positions(self, state, segment)
            with self._mode_lock:
                guard()
                orders = plan(initial)
            for order in orders:
                name = order.tradingsymbol
                try:
                    if name in state.exit_requests:
                        previous = state.exit_requests[name]
                        if previous is None:
                            raise OrderOutcomeUnknown("Reconcile the uncertain exit before further action.")
                        rows = api.call(state, api.query, "order", exchange_code=order.exchange, order_id=previous)["data"]
                        if not _broker_snapshot(rows, previous, order.exchange)["is_terminal"]:
                            raise ValidationError("An exit is already pending.")
                    _check_pending(self, state, order)
                    checked = monotonic()
                    current = _live_positions(self, state, segment)
                    key = name, order.exchange
                    if current.get(key) != initial[key]:
                        raise ValidationError("Position changed. Reconcile before exiting.")
                    requests.budget.acquire()
                    with self._mode_lock:
                        guard()
                        fresh = self.validate_order(name, exchange=order.exchange, quantity=order.quantity,
                            transaction_type=order.transaction_type, order_type="LIMIT", price=order.price,
                            validity=order.validity)
                        if fresh.stock_code != order.stock_code or monotonic() - checked > 5:
                            raise ValidationError("Position verification expired or instrument changed.")
                        self._order_safety.check(fresh)
                        if automation_check is not None:
                            automation_check(fresh)
                        try:
                            oid = placement.squareoff(state, fresh)
                        except (OrderOutcomeUnknown, KeyboardInterrupt, SystemExit):
                            self._order_safety.record(fresh, None)
                            state.exit_requests[name] = None
                            raise
                        self._order_safety.record(fresh, oid)
                        state.exit_requests[name] = oid
                        state.order_exchanges[oid] = order.exchange
                        state.live_orders[oid] = fresh
                        submitted[name] = oid
                except BreezeXError as error:
                    if submitted:
                        raise BatchExitError(submitted, name, error) from error
                    raise
        return submitted
