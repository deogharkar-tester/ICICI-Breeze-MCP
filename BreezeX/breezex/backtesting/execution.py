"""Single-instrument, full-fill OHLC order simulation. No broker dependencies."""
from decimal import Decimal
from numbers import Integral

from ..charges import _amount
from ..exceptions import ValidationError
from .sessions import SessionExecution
from .protection import ProtectiveExits
from .capital import CapitalLedger
from .costs import FillCosts


def _quantity(value):
    if isinstance(value, bool) or not isinstance(value, Integral) or value <= 0:
        raise ValidationError("Use a positive integer quantity.")
    return int(value)


def _choice(value, options):
    if not isinstance(value, str) or value.strip().upper() not in options:
        raise ValidationError(f"Choose one of {', '.join(options)}.")
    return value.strip().upper()


def _terms(side, kind, quantity, price, trigger):
    limit = _amount(price, "price", positive=True) if price is not None else None
    stop = _amount(trigger, "trigger_price", positive=True) if trigger is not None else None
    if (limit is not None) != (kind in ("LIMIT", "STOP_LIMIT")):
        raise ValidationError("Only limit and stop-limit orders require a price.")
    if (stop is not None) != (kind in ("STOP_MARKET", "STOP_LIMIT")):
        raise ValidationError("Only stop orders require a trigger_price.")
    if limit is not None and stop is not None:
        if (side == "BUY" and limit < stop) or (side == "SELL" and limit > stop):
            raise ValidationError("Buy stop limits must be at or above the trigger, sell limits at or below.")
    return dict(quantity=_quantity(quantity), price=limit, trigger_price=stop)


def _match(order, opening, high, low, touch):
    """Return (price, at_open) or None. Intrabar times are unknowable from OHLC."""
    buy = order["transaction_type"] == "BUY"
    limit, stop = order["price"], order["trigger_price"]
    if stop is not None and not order["triggered"]:
        if (high < stop if buy else low > stop):
            return None
        order["triggered"] = True
        if not (opening >= stop if buy else opening <= stop):
            # Continuous move to the trigger. Do not reuse an earlier bar extreme.
            if limit == stop and not touch:
                return None
            return stop, False
    if limit is None:
        return opening, True
    better = opening < limit if buy else opening > limit
    if better or (touch and opening == limit):
        return opening, True
    extreme = low if buy else high
    crossed = extreme < limit if buy else extreme > limit
    if crossed or (touch and extreme == limit):
        return limit, False
    return None


class SimulatedOrders(SessionExecution, FillCosts, CapitalLedger, ProtectiveExits):
    """Order API scoped to a single replay snapshot."""

    _position_columns = ("POSITION_QTY", "AVG_PRICE", "REALIZED_PNL", "BALANCE",
                         "MARGIN_USED", "AVAILABLE_CAPITAL", "MARGIN_UTILIZATION",
                         "GROSS_PNL", "TOTAL_CHARGES", "SLIPPAGE_COST", "NET_PNL")

    def _configure_execution(self, execute_orders, quantity, limit_fill):
        if type(execute_orders) is not bool:
            raise ValidationError("execute_orders must be boolean.")
        self._auto = execute_orders
        if self._rules.active:
            self._position_columns += ("STOPLOSS", "TARGET")
        self._position_columns += ("EXIT_REASON",)
        self._units = self._sizing.units if quantity is None else self._check_units(quantity)
        if self._auto and self._units is None and self._sizing.risk_percent and not self._rules.stop:
            raise ValidationError("Risk sizing requires set_stoploss() before automatic execution.")
        self._touch = _choice(limit_fill, ("TOUCH", "THROUGH")) == "TOUCH"
        self._sequence = 0

    def _check_units(self, quantity):
        units = _quantity(quantity)
        if units % self._sizing.lot_size:
            raise ValidationError("Quantity must be a multiple of lot_size.")
        return units

    def _reset_orders(self):
        self._reset_costs()
        self._reset_holding()
        self._orders = {}
        self._pending = {}
        self._trades = []
        self._net = 0
        self._average = Decimal(0)
        self._realized = Decimal(0)
        self._margin = Decimal(0)
        self._positions = []
        self._clear_levels()

    def _order(self, order_id):
        if not isinstance(order_id, str) or order_id not in self._orders:
            raise ValidationError("Unknown simulated order ID.")
        return self._orders[order_id]

    def _submit(self, side, quantity, kind, price, trigger, validity):
        side = _choice(side, ("BUY", "SELL"))
        validity = _choice(validity, ("DAY", "GTC"))
        kind = _choice(kind, ("MARKET", "LIMIT", "STOPLOSS", "STOP_MARKET", "STOP_LIMIT"))
        if kind == "STOPLOSS":
            kind = "STOP_LIMIT" if price is not None else "STOP_MARKET"
        if self._auto and quantity is None and kind == "MARKET":
            terms = dict(quantity=None, price=None, trigger_price=None)
        else:
            terms = _terms(side, kind, self._check_units(quantity), price, trigger)
        self._sequence += 1
        order_id = f"SIM-{self._sequence}"
        order = dict(order_id=order_id, transaction_type=side, order_type=kind,
                     validity=validity, submitted_at=self.current_time, status="OPEN",
                     triggered=False, execution_price=None, filled_at=None, **terms)
        if self._contract:
            from dataclasses import asdict
            order.update(asdict(self._contract))
        self._orders[order_id] = self._pending[order_id] = order
        return order_id

    def place_order(self, transaction_type, quantity, order_type="MARKET", *,
                    price=None, trigger_price=None, validity="DAY"):
        """Queue a manual order after a non-warm-up close for the next observed bar."""
        if self._auto:
            raise ValidationError("Use a manual replay to place orders.")
        if self._position < 0 or self._frame.is_warmup.iat[self._position]:
            raise ValidationError("Step past warm-up before submitting an order.")
        if self._session_rules.settle_at_end and self.status == "FINISHED":
            raise ValidationError("Replay has settled.")
        if self._at_expiry():
            raise ValidationError("Contract has expired.")
        if self.session_closed and _choice(validity, ("DAY", "GTC")) == "DAY":
            raise ValidationError("The session has closed. Use GTC for the next session.")
        return self._submit(transaction_type, quantity, order_type, price, trigger_price, validity)

    def _editable(self, order_id):
        order = self._order(order_id)
        if self._auto or order_id not in self._pending:
            raise ValidationError("Only pending manual orders can be changed.")
        return order

    def modify_order(self, order_id, *, quantity=None, price=None, trigger_price=None):
        order = self._editable(order_id)
        if quantity is None and price is None and trigger_price is None:
            raise ValidationError("Supply at least one change.")
        if order["triggered"] and trigger_price is not None:
            raise ValidationError("Cannot change an activated trigger.")
        terms = _terms(order["transaction_type"], order["order_type"],
                       order["quantity"] if quantity is None else self._check_units(quantity),
                       order["price"] if price is None else price,
                       order["trigger_price"] if trigger_price is None else trigger_price)
        order.update(terms)
        return order_id

    def cancel_order(self, order_id):
        self._editable(order_id)["status"] = "CANCELLED"
        del self._pending[order_id]
        return order_id

    def get_order_details(self, order_id):
        return self._order(order_id).copy()

    def get_order_status(self, order_id):
        return self._order(order_id)["status"]

    def get_execution_price(self, order_id):
        return self._order(order_id)["execution_price"]

    def get_orderbook(self):
        return [order.copy() for order in self._orders.values()]

    def get_tradebook(self):
        return [trade.copy() for trade in self._trades]

    def get_position(self):
        return dict(quantity=self._net, average_price=self._average, realized_pnl=self._realized)

    def _reject(self, order, reason):
        order.update(status="REJECTED", rejection_reason=reason)
        del self._pending[order["order_id"]]

    def _entry_balance(self, realized):
        return self._initial_capital + realized - self._total_charges

    def _fill(self, order, reference, when, at_open, *, at_close=False):
        rates = self._rates(when.date())
        price = self._execution_price(order, reference, rates)
        if order["quantity"] is None:
            units, reason = self._entry_units(price, rates)
            if not units:
                self._reject(order, reason)
                return
            order["quantity"] = units
        signed = order["quantity"] * (1 if order["transaction_type"] == "BUY" else -1)
        old, new = self._net, self._net + signed
        increasing = old * signed >= 0 or old * new < 0
        if (self._auto and not increasing and "exit_reason" not in order
                and not self._signal_exit_allowed(when)):
            self._reject(order, "Outside strategy exit window")
            return
        if increasing and not self._entry_allowed(when, at_open):
            self._reject(order, "Outside entry window")
            return
        if price < 0 or (increasing and price == 0):
            self._reject(order, "Invalid execution price")
            return
        if (new < 0 and self._contract and self._contract.instrument != "FUT"
                and self._contract.margin_per_lot is None):
            self._reject(order, "Short options require margin_per_lot")
            return
        fees = self._charges(order["transaction_type"], order["quantity"], price, rates)
        average, realized, margin = self._project_fill(signed, price)
        if increasing:
            if self._rules.active and not self._can_arm(average, new):
                self._reject(order, "Invalid exit levels or unavailable ATR")
                return
            if margin + fees["total_charges"] > self._entry_balance(realized):
                self._reject(order, "Insufficient capital")
                return
        self._average, self._realized, self._margin = average, realized, margin
        self._net = new
        self._track_holding(old)
        self._record_costs(order, reference, price, rates, fees)
        if self._rules.active:
            self._arm(old, when)
        order.update(status="FILLED", execution_price=price, filled_at=when,
                     fill_phase="CLOSE" if at_close else "OPEN" if at_open else "INTRABAR")
        self._trades.append(order.copy())
        del self._pending[order["order_id"]]

    def _process_orders(self, i):
        trades_before = len(self._trades)
        overdue = self._overdue_exit()
        if self._pending or (self._rules.active and self._net):
            today = self.session_date
            bars = self._frame
            opening, high, low = (Decimal(str(bars[k].iat[i])) for k in ("open", "high", "low"))
            start = self._bar_open()
            intrabar = []
            for key, order in list(self._pending.items()):
                if order["validity"] == "DAY" and order["submitted_at"].date() != today:
                    order["status"] = "EXPIRED"
                    del self._pending[key]
                    continue
                match = _match(order, opening, high, low, self._touch)
                if match is not None:
                    price, at_open = match
                    if at_open:
                        self._fill(order, price, start, True)
                    else:
                        intrabar.append((order, price))
                elif order["validity"] == "DAY" and self.session_closed:
                    order["status"] = "EXPIRED"
                    del self._pending[key]
            if self._rules.active and self._net:
                self._protect(start, opening, high, low)
            for order, price in intrabar:
                if order["order_id"] in self._pending:
                    self._fill(order, price, self.current_time, False)
        settled = self._settle_bar()
        if self._auto:
            signal = self._signals.iat[i] if self._signals is not None else self._rule_signals[i]
            if isinstance(signal, str) and not self._pending and not settled and not overdue:
                if signal == "BUY" and not self._net:
                    self._submit("BUY" if self._direction > 0 else "SELL", self._units, "MARKET", None, None, self._validity)
                elif signal == "SELL" and self._net:
                    self._submit("SELL" if self._net > 0 else "BUY", abs(self._net), "MARKET", None, None, self._validity)
            status = self.get_capital_status()
            state = (self._net, self._average, self._realized, status["balance"],
                     status["margin_used"], status["available_capital"], status["margin_utilization"],
                     self._realized, self._total_charges, self._slippage_cost, self._realized - self._total_charges)
            if self._rules.active:
                state += (self._stop, self._target)
            reason = self._trades[-1].get("exit_reason") if len(self._trades) > trades_before else None
            self._positions.append(state + (reason,))
