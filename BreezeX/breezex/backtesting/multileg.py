"""Synchronized, whole-basket market orders for one options expiry."""
from collections.abc import Mapping
from dataclasses import asdict
from datetime import date
from decimal import Decimal

from ..charges import _amount
from ..exceptions import ValidationError
from .capital import _units
from .execution import _choice
from .protection import ExitRules
from .replay import CandleReplay


class _Leg(CandleReplay):
    """Use the common balance sampled before any member of a basket fills."""

    def _entry_balance(self, realized):
        return self.balance

    def requirement(self, i):
        order = next(iter(self._pending.values()))
        rates = self._rates(self._frame.timestamp.iat[i].date())
        reference = Decimal(str(self._frame.open.iat[i]))
        price = self._execution_price(order, reference, rates)
        if price <= 0:
            return None
        fees = self._charges(order["transaction_type"], self.units, price, rates)
        margin = self._project_fill(self._direction * self.units, price)[2]
        return margin + fees["total_charges"]

    def submit(self, reason, group):
        buying = self._direction > 0 if reason == "ENTRY" else self._net < 0
        side = "BUY" if buying else "SELL"
        key = self._submit(side, self.units, "MARKET", None, None, self._validity)
        order = self._pending[key]
        order["basket_id"] = group
        if reason != "ENTRY":
            order["exit_reason"] = reason

    def mark(self, i):
        return (Decimal(str(self._frame.close.iat[i])) - self._average) * self._net


def _preflight(legs, i, balance):
    first = next(iter(legs.values()))
    if not first._pending:
        return
    order = next(iter(first._pending.values()))
    stamp = first._frame.timestamp.iat[i]
    if order["validity"] == "DAY" and order["submitted_at"].date() != stamp.date():
        return  # Normal replay expires all DAY orders.
    reason = None
    if not first._net:
        needed = [leg.requirement(i) for leg in legs.values()]
        if None in needed:
            reason = "Invalid basket execution price"
        elif sum(needed) > balance:
            reason = "Insufficient basket capital"
    elif order.get("exit_reason") == "SIGNAL":
        if stamp == stamp.normalize():
            from ..trading_calendar import session_open
            stamp = stamp.combine(stamp.date(), session_open(stamp.date()))
        if not first._signal_exit_allowed(stamp):
            reason = "Outside strategy exit window"
    for leg in legs.values():
        leg.balance = balance
        if reason:
            leg._reject(next(iter(leg._pending.values())), reason)


def _run(frame, legs, capital, stop, target):
    import pandas as pd
    first = next(iter(legs.values()))
    group = 0
    balance = capital
    rows, trades = [], []
    for i, signal in enumerate(frame.SIGNAL):
        _preflight(legs, i, balance)
        before = len(first._trades)
        for leg in legs.values():
            leg._advance()
        if any(len(leg._trades) != len(first._trades) for leg in legs.values()):
            raise RuntimeError("Basket legs lost synchronization.")
        for index in range(before, len(first._trades)):
            for name, leg in legs.items():
                trade = leg._trades[index]
                trade["basket_id"] = group
                trades.append(dict(trade, leg=name, order_id=f"{name}-{trade['order_id']}"))
        last = first._trades[-1] if len(first._trades) > before else {}
        exit_reason = last.get("exit_reason")
        gross = sum(leg._realized for leg in legs.values())
        charges = sum(leg._total_charges for leg in legs.values())
        margin = sum(leg._margin for leg in legs.values())
        marks = {name: leg.mark(i) for name, leg in legs.items()}
        unrealized = sum(marks.values())
        balance = capital + gross - charges
        row = dict(POSITION_OPEN=bool(first._net), MARGIN_USED=margin, BALANCE=balance,
                   AVAILABLE_CAPITAL=balance - margin, GROSS_PNL=gross, TOTAL_CHARGES=charges,
                   NET_PNL=gross - charges, UNREALIZED_PNL=unrealized,
                   EQUITY=balance + unrealized, EXIT_REASON=exit_reason)
        for name, leg in legs.items():
            row[name + "_qty"] = leg._net
            row[name + "_pnl"] = leg._realized - leg._total_charges + marks[name]
        rows.append(row)
        if (first._at_expiry() or (first._validity == "DAY" and first.current_time.time() >= first._cutoff())
                or (first._session_rules.settle_at_end and first.status == "FINISHED")
                or (exit_reason and exit_reason != "SIGNAL")):
            continue
        reason = None
        if first._net:
            if stop is not None and unrealized <= -stop:
                reason = "BASKET_STOPLOSS"
            elif target is not None and unrealized >= target:
                reason = "BASKET_TARGET"
            elif isinstance(signal, str) and signal == "SELL":
                reason = "SIGNAL"
        elif isinstance(signal, str) and signal == "BUY":
            group += 1
            reason = "ENTRY"
        if reason:
            for leg in legs.values():
                leg.submit(reason, group)
    orders = [dict(order, leg=name, order_id=f"{name}-{order['order_id']}")
              for name, leg in legs.items() for order in leg.get_orderbook()]
    result = pd.concat([frame, pd.DataFrame(rows, index=frame.index)], axis=1)
    summaries = {name: leg.get_cost_summary() for name, leg in legs.items()}
    result.attrs.update(mode=first._config.mode, bars=len(result), trades=trades, orders=orders,
                        leg_costs=summaries,
                        costs={k: sum(s[k] for s in summaries.values()) for k in next(iter(summaries.values()))},
                        capital=dict(initial_capital=capital, balance=balance, margin_used=margin,
                                     available_capital=balance - margin, equity=balance + unrealized),
                        contracts={n: dict(asdict(leg._contract), quantity=leg.units)
                                   for n, leg in legs.items()},
                        strategy=frame.attrs["strategy"])
    return result


class MultiLegOptions:
    def run_option_strategy_backtest(self, plan, candles, *, lot_size, expiry=None, margins=None,
                                     timeframe=1, signal_data=None, warmup_bars=0, strict=True,
                                     stop_loss=None, target=None, lots_multiplier=1):
        """Replay fixed option contracts using historical leg premiums, never live selectors."""
        from ..option_selection import PERIODS
        from ..option_strategy import OptionStrategy
        if not isinstance(plan, OptionStrategy) or plan.stock_entry is not None or len(plan.legs) < 2:
            raise ValidationError("Supply a strategy with at least two option legs and no stock holding.")
        multiplier = _units(lots_multiplier, "lots_multiplier")
        selectors = {leg.expiry for leg in plan.legs}
        if len(selectors) != 1:
            raise ValidationError("Historical baskets require one shared expiry.")
        selector = selectors.pop()
        if isinstance(expiry, date):
            expiry = expiry.isoformat()
        if isinstance(selector, str) and selector not in PERIODS:
            if expiry is not None and expiry != selector:
                raise ValidationError("Historical expiry conflicts with the strategy date.")
            expiry = selector
        if expiry is None:
            raise ValidationError("Supply the actual historical expiry as YYYY-MM-DD.")
        names = {leg.name for leg in plan.legs}
        if not isinstance(candles, Mapping) or set(candles) != names:
            raise ValidationError("Supply one historical candle frame per named leg.")
        margins = {} if margins is None else margins
        if not isinstance(margins, Mapping) or not set(margins) <= names:
            raise ValidationError("Supply margin per lot keyed by leg name.")
        legs = {}
        for leg in plan.legs:
            if isinstance(leg.strike, str):
                raise ValidationError("Use fixed historical strikes selected before replay.")
            legs[leg.name] = dict(data=candles[leg.name], instrument=leg.instrument, strike=leg.strike,
                                  direction=leg.direction, lots=leg.lots * multiplier,
                                  margin_per_lot=margins.get(leg.name))
        result = self.run_multileg_backtest(legs, symbol=plan.symbol, expiry=expiry, lot_size=lot_size,
            timeframe=timeframe, is_index=plan.config.exchange == "INDEX", signal_data=signal_data,
            warmup_bars=warmup_bars, strict=strict, stop_loss=stop_loss, target=target, net_premium=True)
        result.attrs["option_strategy"] = plan.to_dict()
        result.attrs["lots_multiplier"] = multiplier
        return result

    def run_multileg_backtest(self, legs, *, symbol, expiry, lot_size, timeframe=1, is_index=False,
                              signal_data=None, warmup_bars=0, strict=True, stop_loss=None, target=None,
                              net_premium=False):
        """Run a same-expiry basket. Stop and target use open basket gross INR at close."""
        from .engine import BacktestEngine
        if type(net_premium) is not bool:
            raise ValidationError("net_premium must be boolean.")
        if not isinstance(legs, Mapping) or len(legs) < 2:
            raise ValidationError("Supply at least two named option legs.")
        stop = None if stop_loss is None else _amount(stop_loss, "stop_loss", positive=True)
        target = None if target is None else _amount(target, "target", positive=True)
        with self._lock:
            if self._exits.active or self._sizing is not None:
                raise ValidationError("Clear single-position exits and sizing. Use leg lots and basket limits.")
            config, session, strategy = self._config, self._session_rules, self._strategy
            schedules = tuple(sorted(self._schedules.items(), reverse=True))
        source = BacktestEngine()
        common = dict(timeframe=timeframe, warmup_bars=warmup_bars, strict=strict)
        if signal_data is not None:
            source.prepare_backtest_data(signal_data, **common)
        replays, seen = {}, set()
        for name, terms in legs.items():
            if not isinstance(name, str) or not name.isidentifier() or name.lower() in replays:
                raise ValidationError("Supply unique leg names using letters, digits and underscores.")
            name = name.lower()
            required = {"data", "instrument", "strike", "direction"}
            if (not isinstance(terms, Mapping) or not required.issubset(terms)
                    or set(terms) - required - {"lots", "margin_per_lot"}):
                raise ValidationError("Each leg requires data, instrument, strike and direction.")
            params = dict(terms)
            lots = _units(params.pop("lots", 1), "lots")
            _choice(params["instrument"], ("CE", "PE"))
            engine = BacktestEngine()
            frame = engine.prepare_derivative_data(symbol=symbol, expiry=expiry, lot_size=lot_size,
                                                   is_index=is_index, **params, **common)
            contract = engine._contract
            key = (contract.instrument, contract.strike)
            if key in seen:
                raise ValidationError("Combine duplicate contracts into a single leg.")
            seen.add(key)
            if source._data is None:
                source._data = frame.copy()
            for col in ("timestamp", "candle_end"):
                if not source._data[col].equals(frame[col]):
                    raise ValidationError("All legs and signals require identical candle intervals.")
            for suffix in ("close", "qty", "pnl"):
                if name + "_" + suffix in source._data:
                    raise ValidationError("Leg output conflicts with a source column.")
            source._data[name + "_close"] = frame.close
            leg = _Leg(frame, None, 0, execute_orders=False, quantity=None, limit_fill="TOUCH",
                       config=config, sizing=contract.sizing(None), contract=contract,
                       rules=ExitRules(), atr=None, schedules=schedules, session_rules=session)
            leg.units = lots * contract.lot_size
            replays[name] = leg
        if net_premium:
            if "net_premium" in source._data:
                raise ValidationError("net_premium conflicts with a source column.")
            # Signed premium points for the full lot ratio, before lot size and charges.
            source._data["net_premium"] = sum(
                source._data[name + "_close"].map(lambda v: Decimal(str(v)))
                * (leg._direction * (leg.units // leg._contract.lot_size))
                for name, leg in replays.items()).astype(float)
        source._strategy = strategy
        return _run(source.run_backtest(), replays, config.initial_capital, stop, target)
