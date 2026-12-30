"""Offline options strategy definitions and defaults. No broker or execution state."""
from collections.abc import Iterable, Mapping
from decimal import Decimal
from dataclasses import asdict, dataclass, fields, replace
from datetime import date
from threading import RLock

from .automation_fno import Route
from . import option_capital, option_payoff, option_selection
from .exceptions import InvalidExpiryError, ValidationError
from .pricing import _number
from .quotes import validate as validate_age
from .iv_statistics import IVStatistics
from .symbol_mapper import normalize
from .volatility import number


def _expiry(value):
    """Validate the selector without assuming an instrument is listed."""
    if type(value) is int and value >= 0:
        return value
    if type(value) is date:
        return value.isoformat()
    if isinstance(value, str):
        value = value.strip().upper()
        if value in option_selection.PERIODS:
            return value
        if value in ("NEAREST", "NEXT"):
            return int(value == "NEXT")
        try:
            parsed = date.fromisoformat(value)
            if parsed.isoformat() == value:
                return value
        except ValueError:
            pass
    raise InvalidExpiryError("Use a nonnegative expiry index, named period or YYYY-MM-DD date.")


@dataclass(frozen=True, slots=True)
class OptionStrategyConfig:
    """PAPER planning settings. Exchange identifies the underlying, not the option."""
    exchange: str = "INDEX"
    expiry: int | str | date = 0
    lots: int = 1
    mode: str = "PAPER"
    max_age_seconds: int | float = 5
    risk_free_rate: float | None = None
    dividend_yield: float = 0.0

    def __post_init__(self):
        if not isinstance(self.mode, str) or self.mode.strip().upper() != "PAPER":
            raise ValidationError("Options strategy planning supports PAPER mode only.")
        if not isinstance(self.exchange, str) or self.exchange.strip().upper() not in ("INDEX", "NSE"):
            raise ValidationError("Use INDEX for an index or NSE for a stock underlying.")
        if type(self.lots) is not int or self.lots <= 0:
            raise ValidationError("Use a positive whole number of lots.")
        validate_age(self.max_age_seconds, True)
        object.__setattr__(self, "mode", "PAPER")
        object.__setattr__(self, "exchange", self.exchange.strip().upper())
        object.__setattr__(self, "expiry", _expiry(self.expiry))
        if self.risk_free_rate is not None:
            object.__setattr__(self, "risk_free_rate", number(self.risk_free_rate, "risk-free rate"))
        object.__setattr__(self, "dividend_yield", number(self.dividend_yield, "dividend yield"))


_SETTINGS = frozenset(field.name for field in fields(OptionStrategyConfig))


def _updated(config, changes):
    unknown = changes.keys() - _SETTINGS
    if unknown:
        raise ValidationError(f"Unknown options strategy settings: {', '.join(sorted(unknown))}.")
    return replace(config, **changes)


def _leg_key(name):
    if not isinstance(name, str) or not name.isidentifier():
        raise ValidationError("Use a leg identifier such as long_call.")
    return name.casefold()


@dataclass(frozen=True, slots=True)
class OptionLeg:
    """One planned contract. Fixed strikes use decimal arithmetic."""
    name: str
    instrument: str
    direction: str
    strike: str | int | float | Decimal = "ATM"
    steps: int = 1
    lots: int = 1
    expiry: int | str | date = 0

    premium: Decimal | str | float | int | None = None
    premium_rule: str = "NEAREST"
    tolerance: Decimal | str | float | int | None = None
    delta: Decimal | str | float | int | None = None
    hedge_distance: Decimal | str | float | int | None = None

    def __post_init__(self):
        _leg_key(self.name)
        if not isinstance(self.direction, str) or self.direction.strip().upper() not in ("LONG", "SHORT"):
            raise ValidationError("Use LONG or SHORT for the leg direction.")
        if (not isinstance(self.instrument, str) or self.instrument.strip().upper()
                not in ("CALL", "PUT", "CE", "PE")):
            raise ValidationError("Use CE or PE for an option leg.")
        if self.strike is None or self.lots is None:
            raise ValidationError("Supply an option strike and positive whole lots.")
        expiry = _expiry(self.expiry)
        selector = self.strike.strip().upper() if isinstance(self.strike, str) else None
        dynamic = selector in ("PREMIUM", "DELTA")
        if selector == "WING":
            if type(self.steps) is not int or self.steps < 1:
                raise ValidationError("Use positive whole wing steps.")
            if self.hedge_distance is not None:
                if self.steps != 1:
                    raise ValidationError("Choose a hedge distance or custom wing steps.")
                object.__setattr__(self, "hedge_distance", _number(self.hedge_distance))
        elif self.hedge_distance is not None:
            raise ValidationError("A hedge distance requires a WING selector.")
        rule = self.premium_rule.strip().upper() if isinstance(self.premium_rule, str) else ""
        if rule not in ("NEAREST", "AT_MOST", "AT_LEAST"):
            raise ValidationError("Use NEAREST, AT_MOST or AT_LEAST for premium_rule.")
        if selector == "PREMIUM":
            object.__setattr__(self, "premium", _number(self.premium))
        elif self.premium is not None or rule != "NEAREST":
            raise ValidationError("Premium settings require a PREMIUM strike selector.")
        if selector == "DELTA":
            target = option_selection.signed_delta(self.delta, self.instrument, target=True)
            object.__setattr__(self, "delta", target)
        elif self.delta is not None:
            raise ValidationError("Delta settings require a DELTA strike selector.")
        if self.tolerance is not None:
            if not dynamic:
                raise ValidationError("Tolerance requires a premium or Delta target.")
            object.__setattr__(self, "tolerance", _number(self.tolerance, zero=True))
        object.__setattr__(self, "premium_rule", rule)
        dynamic = dynamic or selector == "WING"
        route = Route.configure(self.instrument, 0, None if dynamic else self.strike,
                                1 if selector == "WING" else self.steps, self.lots)
        object.__setattr__(self, "instrument", "CE" if route.product == "CALL" else "PE")
        object.__setattr__(self, "direction", self.direction.strip().upper())
        object.__setattr__(self, "strike", selector if dynamic else route.strike)
        object.__setattr__(self, "expiry", expiry)

    def terms(self):
        strike = str(self.strike) if isinstance(self.strike, Decimal) else self.strike
        terms = dict(instrument=self.instrument, direction=self.direction, strike=strike,
                     steps=self.steps, lots=self.lots, expiry=self.expiry)
        if self.premium is not None:
            terms.update(premium=str(self.premium), premium_rule=self.premium_rule)
        if self.delta is not None:
            terms["delta"] = str(self.delta)
        if self.tolerance is not None:
            terms["tolerance"] = str(self.tolerance)
        if self.hedge_distance is not None:
            terms["hedge_distance"] = str(self.hedge_distance)
        return terms


_LEG_FIELDS = {field.name for field in fields(OptionLeg)} - {"name"}


def _make_leg(name, terms, config):
    if (not isinstance(terms, Mapping) or not {"instrument", "direction"} <= terms.keys()
            or set(terms) - _LEG_FIELDS):
        raise ValidationError("Supply instrument, direction and optional strike, steps, lots and expiry.")
    if "premium" in terms and "strike" not in terms:
        terms = dict(terms, strike="PREMIUM")
    if "delta" in terms and "strike" not in terms:
        terms = dict(terms, strike="DELTA")
    return OptionLeg(name, **{"expiry": config.expiry, "lots": config.lots, **terms})


def _custom_leg(item, index, config):
    if isinstance(item, OptionLeg):
        return item
    if not isinstance(item, Mapping):
        raise ValidationError(f"Leg {index} must be an OptionLeg or a dictionary.")
    terms = dict(item)
    label = terms.pop("name", f"leg_{index}")
    return _make_leg(label, terms, config)


_STOCK_PLANS = {"COVERED_CALL": ("short_call", "CE", "SHORT"),
                "PROTECTIVE_PUT": ("long_put", "PE", "LONG")}
_DEBITS = {"BULL_CALL": "CE", "BEAR_PUT": "PE"}
_CREDITS = {"BULL_PUT": "PE", "BEAR_CALL": "CE"}
_RATIOS = {"CALL_RATIO": "CE", "PUT_RATIO": "PE"}
_BACKSPREADS = {"CALL_BACKSPREAD": "CE", "PUT_BACKSPREAD": "PE"}
_VERTICALS = {**_DEBITS, **_CREDITS, **_RATIOS, **_BACKSPREADS}


def _short_anchor(kind):
    return kind in _CREDITS or kind in _BACKSPREADS


def _validate_calendar(legs, kind):
    if tuple(leg.name for leg in legs) != ("near", "far"):
        raise ValidationError("Supply near and far legs in expiry order.")
    near, far = legs
    if near.instrument != far.instrument or near.direction == far.direction or near.lots != far.lots:
        raise ValidationError("Use opposite sides of the same option type with matching lots.")
    a, b = near.expiry, far.expiry
    if a == b or (type(a) is type(b) and a not in option_selection.PERIODS
                  and b not in option_selection.PERIODS and a > b):
        raise ValidationError("The far expiry must follow the near expiry.")
    if kind == "CALENDAR" and near.strike == far.strike and near.strike == "ATM":
        return
    if not all(isinstance(leg.strike, Decimal) for leg in legs):
        raise ValidationError("Use a shared ATM strike or fixed strikes.")
    if (near.strike == far.strike) != (kind == "CALENDAR"):
        raise ValidationError("Calendars require equal strikes and diagonals require different strikes.")


def _validate_vertical(legs, kind):
    side = _VERTICALS[kind]
    suffix = "call" if side == "CE" else "put"
    if tuple((leg.name, leg.instrument, leg.direction) for leg in legs) != (
            (f"long_{suffix}", side, "LONG"), (f"short_{suffix}", side, "SHORT")):
        raise ValidationError("A vertical spread requires a long and a short of the same option type.")
    buy, sell = legs
    if buy.expiry != sell.expiry:
        raise ValidationError("Vertical spread legs must share expiry.")
    anchor, wing = (sell, buy) if _short_anchor(kind) else (buy, sell)
    if kind in _RATIOS or kind in _BACKSPREADS:
        if anchor.lots >= wing.lots:
            raise ValidationError("The outer strike must have more lots than the reference strike.")
    elif buy.lots != sell.lots:
        raise ValidationError("Vertical spread legs must share lots.")
    if wing.strike == "WING" and (anchor.strike == "ATM" or isinstance(anchor.strike, Decimal)):
        return
    if not isinstance(anchor.strike, Decimal) or not isinstance(wing.strike, Decimal):
        raise ValidationError("Use a fixed pair or an ATM or fixed reference with a relative wing.")
    if (side == "CE" and anchor.strike >= wing.strike) or (side == "PE" and anchor.strike <= wing.strike):
        raise ValidationError("The outer strike must be higher for calls and lower for puts.")


_IRON_LEGS = (("long_put", "PE", "LONG"), ("short_put", "PE", "SHORT"),
           ("short_call", "CE", "SHORT"), ("long_call", "CE", "LONG"))


def _validate_iron(legs, kind):
    if tuple((leg.name, leg.instrument, leg.direction) for leg in legs) != _IRON_LEGS:
        raise ValidationError("Supply two short options and their matching long wings.")
    if len({(leg.expiry, leg.lots) for leg in legs}) != 1:
        raise ValidationError("All four legs must share lots and expiry.")
    low, put, call, high = (leg.strike for leg in legs)
    if kind == "IRON_BUTTERFLY":
        if put != call or (isinstance(put, str) and put != "ATM"):
            raise ValidationError("Iron butterfly shorts must share one fixed or ATM strike.")
        if low == high == "WING":
            return
        if not all(isinstance(leg.strike, Decimal) for leg in legs) or not low < put < high:
            raise ValidationError("Use a lower put, shared centre and higher call.")
    elif all(isinstance(leg.strike, Decimal) for leg in legs):
        if not low < put < call < high:
            raise ValidationError("Iron condor strikes must increase from long put through long call.")
    elif not (low == high == "WING" and put == call and put in ("OTM", "DELTA")):
        raise ValidationError("Use two OTM or Delta legs with wings, or four fixed strikes.")


@dataclass(frozen=True, slots=True)
class OptionStrategy(IVStatistics):
    """A named underlying and a frozen snapshot of its planning settings."""
    name: str
    symbol: str
    config: OptionStrategyConfig = OptionStrategyConfig()
    legs: tuple[OptionLeg, ...] = ()
    strategy_type: str = "CUSTOM"
    stock_entry: Decimal | None = None
    shares: int | None = None

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValidationError("Supply a nonempty options strategy name.")
        if not isinstance(self.config, OptionStrategyConfig):
            raise ValidationError("Supply an OptionStrategyConfig.")
        object.__setattr__(self, "name", self.name.strip())
        object.__setattr__(self, "symbol", normalize(self.symbol))

        if not isinstance(self.legs, tuple) or not all(isinstance(leg, OptionLeg) for leg in self.legs):
            raise ValidationError("Supply an immutable tuple of OptionLeg objects.")
        names = set()
        contracts = set()
        for leg in self.legs:
            key = _leg_key(leg.name)
            if key in names:
                raise ValidationError("Leg names must be unique, ignoring case.")
            names.add(key)
            selector = (leg.instrument, leg.expiry, leg.strike, leg.steps, leg.premium, leg.premium_rule, leg.delta)
            if selector in contracts:
                raise ValidationError("Duplicate contract selector. Combine the lots in one leg.")
            contracts.add(selector)
        if self.strategy_type in _STOCK_PLANS:
            if self.config.exchange != "NSE" or len(self.legs) != 1:
                raise ValidationError("Use one option against an NSE share position.")
            leg = self.legs[0]
            if (leg.name, leg.instrument, leg.direction) != _STOCK_PLANS[self.strategy_type]:
                raise ValidationError("A covered call sells a call and a protective put buys a put.")
            if leg.strike == "WING":
                raise ValidationError("Select the option strike independently.")
            if self.shares is not None and (type(self.shares) is not int or self.shares <= 0):
                raise ValidationError("Supply a positive whole share count.")
            object.__setattr__(self, "stock_entry", option_capital._money(self.stock_entry))
            return
        if self.stock_entry is not None or self.shares is not None:
            raise ValidationError("Stock holdings require a covered call or protective put.")
        if self.strategy_type in ("IRON_CONDOR", "IRON_BUTTERFLY"):
            _validate_iron(self.legs, self.strategy_type)
            return
        if self.strategy_type in ("CALENDAR", "DIAGONAL"):
            _validate_calendar(self.legs, self.strategy_type)
            return
        if self.strategy_type in _VERTICALS:
            _validate_vertical(self.legs, self.strategy_type)
            return
        if any(leg.strike == "WING" for leg in self.legs):
            raise ValidationError("WING requires a spread template with a reference leg.")
        if self.strategy_type not in ("CUSTOM", "STRADDLE", "STRANGLE", "SYNTHETIC_FUTURES"):
            raise ValidationError("Unknown options strategy type.")
        if self.strategy_type == "CUSTOM":
            return
        pair = {leg.instrument: leg for leg in self.legs}
        if len(self.legs) != 2 or set(pair) != {"CE", "PE"}:
            raise ValidationError("Supply one call and one put.")
        call, put = pair["CE"], pair["PE"]
        synthetic = self.strategy_type == "SYNTHETIC_FUTURES"
        if call.expiry != put.expiry or call.lots != put.lots:
            raise ValidationError("Both legs must share lots and expiry.")
        if synthetic and call.direction == put.direction:
            raise ValidationError("Synthetic futures require opposite call and put directions.")
        if not synthetic and call.direction != put.direction:
            raise ValidationError("Both legs must share direction.")
        if synthetic or self.strategy_type == "STRADDLE":
            if call.strike != put.strike or (isinstance(call.strike, str) and call.strike != "ATM"):
                raise ValidationError("Both legs must share one ATM or fixed strike.")
        elif isinstance(call.strike, str) or isinstance(put.strike, str):
            if call.strike != "OTM" or put.strike != "OTM":
                raise ValidationError("Use two OTM selectors or two fixed strikes for a strangle.")
        elif put.strike >= call.strike:
            raise ValidationError("The strangle put strike must be below the call strike.")

    def add_leg(self, name, **terms):
        """Return a new draft with one additional leg."""
        return replace(self, legs=self.legs + (_make_leg(name, terms, self.config),))

    def _index(self, name):
        key = _leg_key(name)
        for index, leg in enumerate(self.legs):
            if leg.name.casefold() == key:
                return index
        raise ValidationError("Unknown option leg.")

    def update_leg(self, name, **changes):
        index = self._index(name)
        leg = self.legs[index]
        terms = leg.terms()
        if "strike" not in changes:
            for field in ("premium", "delta"):
                if field in changes:
                    changes.update(strike=field.upper(), steps=1)
                    break
        if "strike" in changes and str(changes["strike"]).strip().upper() != str(leg.strike):
            # A rupee tolerance cannot be reused as a Delta distance.
            for key in ("premium", "premium_rule", "delta", "tolerance"):
                terms.pop(key, None)
        updated = _make_leg(leg.name, {**terms, **changes}, self.config)
        return replace(self, legs=self.legs[:index] + (updated,) + self.legs[index + 1:])

    def remove_leg(self, name):
        index = self._index(name)
        return replace(self, legs=self.legs[:index] + self.legs[index + 1:])

    def get_legs(self):
        """Return independent, ordered leg specifications with effective settings."""
        terms = {leg.name: leg.terms() for leg in self.legs}
        if self.stock_entry is not None:
            return {"stock": dict(instrument="EQ", direction="LONG", entry_price=str(self.stock_entry),
                                  units=self.shares), **terms}
        return terms

    def resolve_expiry(self, client, *, expiry=None):
        """Return the active listed ISO date for a selector or the draft default."""
        selector = self.config.expiry if expiry is None else _expiry(expiry)
        return option_selection.resolve_expiry(self, client, selector)

    def get_premium_candidates(self, client):
        """Return listed trading symbols by premium leg, without requesting quotes."""
        return option_selection.premium_candidates(self, client)

    def get_delta_candidates(self, client):
        """Return listed trading symbols for each Delta leg without fetching market data."""
        return option_selection.delta_candidates(self, client)

    def resolve_legs(self, client, *, spot_price=None, premiums=None, deltas=None):
        """Preview all legs at one supplied spot or fresh cached underlying price."""
        return option_selection.resolve_legs(self, client, spot_price, premiums, deltas)

    def monitor_premium(self, client, *, spot_price=None, premiums=None, deltas=None, max_skew_seconds=None):
        """Resolve contracts once. Supplied selection prices are never reused as live quotes."""
        from .option_monitor import PremiumMonitor
        return PremiumMonitor(self, client, spot_price, premiums, deltas, max_skew_seconds)

    def get_combined_premium(self, client, *, spot_price=None, premiums=None, deltas=None, max_skew_seconds=None):
        """Return unsigned premium points for one reduced lot ratio."""
        monitor = self.monitor_premium(client, spot_price=spot_price, premiums=premiums,
                                       deltas=deltas, max_skew_seconds=max_skew_seconds)
        return monitor.snapshot(premiums=premiums)["combined_premium"]

    def get_synthetic_futures_price(self, client, *, spot_price=None, premiums=None, deltas=None,
                                    max_skew_seconds=None):
        """Return strike plus call premium less put premium for a matched option pair."""
        monitor = self.monitor_premium(client, spot_price=spot_price, premiums=premiums,
                                       deltas=deltas, max_skew_seconds=max_skew_seconds)
        price = monitor.snapshot(premiums=premiums)["synthetic_futures_price"]
        if price is None:
            raise ValidationError("Use one call and one put with the same strike and expiry.")
        return price

    def estimate_capital(self, client, *, spot_price=None, premiums=None, deltas=None,
                         margin_per_lot=None, use_broker=False, available_capital=None, buffer_percent=0):
        """Estimate standalone leg funding in INR. Broker margin reads are opt-in."""
        return option_capital.estimate(
            self, client, spot_price=spot_price, premiums=premiums, deltas=deltas,
            margin_per_lot=margin_per_lot, use_broker=use_broker,
            available_capital=available_capital, buffer_percent=buffer_percent)

    def get_margin(self, client, *, spot_price=None, premiums=None, deltas=None,
                   margin_per_lot=None, use_broker=False):
        """Return unbuffered funding for long premiums plus standalone short margins."""
        return self.estimate_capital(client, spot_price=spot_price, premiums=premiums, deltas=deltas,
                                     margin_per_lot=margin_per_lot, use_broker=use_broker)["base_capital"]

    def get_strategy_greeks(self, client, *, spot_price=None, iv=None, premiums=None, deltas=None,
                            risk_free_rate=None, dividend_yield=None, as_of=None):
        """Return net and per-leg Greeks scaled by signed units on a single valuation snapshot."""
        from .option_greeks import aggregate
        plan = self._valuation_plan(risk_free_rate, dividend_yield)
        return aggregate(plan, client, spot_price, iv, premiums, deltas, as_of)

    def _valuation_plan(self, risk_free_rate, dividend_yield):
        changes = {}
        if risk_free_rate is not None:
            changes["risk_free_rate"] = risk_free_rate
        if dividend_yield is not None:
            changes["dividend_yield"] = dividend_yield
        return replace(self, config=_updated(self.config, changes)) if changes else self

    def get_probability_of_profit(self, client, *, iv, spot_price=None, premiums=None, deltas=None,
                                  total_costs=0, risk_free_rate=None, dividend_yield=None, as_of=None):
        """Estimate risk-neutral probabilities of positive, zero and negative net P&L at expiry."""
        from .option_probability import estimate
        plan = self._valuation_plan(risk_free_rate, dividend_yield)
        return estimate(plan, client, iv, spot_price, premiums, deltas, total_costs, as_of)

    def scenario_analysis(self, client, spot_prices, *, days_forward=0, iv_shifts=0, iv=None,
                          spot_price=None, premiums=None, deltas=None, total_costs=0,
                          risk_free_rate=None, dividend_yield=None, as_of=None):
        """Return a DataFrame for every price, calendar-day offset and additive annual IV shift."""
        from .option_scenarios import simulate
        plan = self._valuation_plan(risk_free_rate, dividend_yield)
        return simulate(plan, client, spot_prices, days_forward=days_forward, iv_shifts=iv_shifts,
                        iv=iv, spot_price=spot_price, premiums=premiums, deltas=deltas,
                        total_costs=total_costs, as_of=as_of)

    def simulate_expiry(self, client, settlement_prices, *, spot_price=None, premiums=None,
                        deltas=None, total_costs=0, iv=None, risk_free_rate=None,
                        dividend_yield=None, as_of=None):
        """Settle the earliest expiry and reprice later options at that same instant."""
        from .option_scenarios import simulate
        plan = self._valuation_plan(risk_free_rate, dividend_yield)
        return simulate(plan, client, settlement_prices, days_forward=0, iv_shifts=0, expiry=True,
                        iv=iv, spot_price=spot_price, premiums=premiums, deltas=deltas,
                        total_costs=total_costs, as_of=as_of)

    def get_near_expiry_pnl(self, client, *, settlement, far_price, premiums=None,
                            spot_price=None, total_costs=0):
        """Scenario P&L in INR using a supplied far-leg mark at the near expiry."""
        if self.strategy_type not in ("CALENDAR", "DIAGONAL"):
            raise ValidationError("Use a calendar or diagonal spread.")
        return option_payoff.near_expiry(self, client, settlement, far_price, premiums,
                                         spot_price, total_costs)

    def get_expiry_payoff(self, client, *, spot_price=None, premiums=None, deltas=None, total_costs=0):
        """Calculate single-expiry P&L bounds and all breakevens from one quote snapshot."""
        return option_payoff.summarize(self, client, spot_price=spot_price, premiums=premiums,
                                       deltas=deltas, total_costs=total_costs)

    def get_max_profit(self, client, **inputs):
        """Maximum nonnegative gain in INR, or Decimal Infinity for unlimited upside."""
        return self.get_expiry_payoff(client, **inputs)["max_profit"]

    def get_max_loss(self, client, **inputs):
        """Maximum loss magnitude in INR, or Decimal Infinity for unlimited downside."""
        return self.get_expiry_payoff(client, **inputs)["max_loss"]

    def get_breakeven(self, client, **inputs):
        """Sorted expiry prices, with inclusive (low, high) pairs for flat zero ranges."""
        return self.get_expiry_payoff(client, **inputs)["breakevens"]

    def plot_payoff(self, client, *, title=None, **inputs):
        """Return an interactive standalone HTML chart from one expiry snapshot."""
        from .option_chart import dashboard
        return dashboard(self.get_expiry_payoff(client, **inputs), self.symbol, title)

    def export_payoff_chart(self, client, path, *, title=None, **inputs):
        """Write a new private HTML file without overwriting existing reports."""
        from .option_chart import export
        return export(self.plot_payoff(client, title=title, **inputs), path)

    def pin_contracts(self, client, *, spot_price=None, premiums=None, deltas=None):
        """Return a new draft with exact listed strikes and dates for each leg."""
        selected = self.resolve_legs(client, spot_price=spot_price, premiums=premiums, deltas=deltas)
        shares = selected["stock"]["units"] if self.stock_entry is not None else None
        return replace(self, shares=shares, legs=tuple(
            replace(leg, expiry=selected[leg.name]["expiry"], strike=selected[leg.name]["strike"],
                    steps=1, hedge_distance=None, delta=None, premium=None, premium_rule="NEAREST", tolerance=None)
            for leg in self.legs))

    def optimize(self, engine, candles, param_grid, **settings):
        """Compare exit thresholds and lot multiples on the same historical contracts."""
        from .backtesting.engine import BacktestEngine
        if not isinstance(engine, BacktestEngine):
            raise ValidationError("Supply a BacktestEngine with entry and exit rules.")
        return engine.optimize_option_strategy(self, candles, param_grid, **settings)

    def backtest(self, engine, candles, **settings):
        """Run this fixed-strike plan against synchronized historical option candles."""
        from .backtesting.engine import BacktestEngine
        if not isinstance(engine, BacktestEngine):
            raise ValidationError("Supply a BacktestEngine with entry and exit rules.")
        return engine.run_option_strategy_backtest(self, candles, **settings)

    def to_automation_kwargs(self):
        """Produce arguments for StrategyEngine.set_multileg_execution without binding a client."""
        if self.stock_entry is not None:
            raise ValidationError("Options-only automation cannot verify or execute the stock holding.")
        if len(self.legs) < 2:
            raise ValidationError("PAPER basket execution needs at least two legs.")
        if any(leg.strike == "WING" for leg in self.legs):
            raise ValidationError("Call pin_contracts() before exporting automatic wings.")
        if self.strategy_type in ("STRADDLE", "SYNTHETIC_FUTURES") and self.legs[0].strike == "ATM":
            raise ValidationError("Call pin_contracts() to lock a shared ATM strike before exporting.")
        if self.strategy_type == "STRANGLE" and self.legs[0].strike == "OTM":
            raise ValidationError("Call pin_contracts() to lock both strangle strikes before exporting.")
        if any(leg.delta is not None for leg in self.legs):
            raise ValidationError("Call pin_contracts() before exporting Delta selections.")
        if any(leg.premium is not None for leg in self.legs):
            raise ValidationError("Call pin_contracts() before exporting premium selections.")
        legs = self.get_legs()
        expiries = {terms.pop("expiry") for terms in legs.values()}
        if len(expiries) != 1:
            raise ValidationError("PAPER basket execution requires a shared expiry.")
        expiry = expiries.pop()
        if expiry in option_selection.PERIODS:
            raise ValidationError("Call pin_contracts() before exporting a named expiry period.")
        return dict(legs=legs, expiry=expiry)

    def to_dict(self):
        """Return a detached, JSON-compatible description."""
        result = dict(name=self.name, symbol=self.symbol, config=asdict(self.config))
        if self.strategy_type != "CUSTOM":
            result["strategy_type"] = self.strategy_type
        if self.legs:
            result["legs"] = self.get_legs()
        return result


class OptionStrategyEngine(IVStatistics):
    """Create independent options drafts without login, market reads or orders."""

    def __init__(self, **settings):
        self._lock = RLock()
        self._initial = self._config = _updated(OptionStrategyConfig(), settings)

    def get_strategy_config(self):
        with self._lock:
            return asdict(self._config)

    def configure_strategy(self, **changes):
        """Validate all changes before applying any of them."""
        with self._lock:
            self._config = _updated(self._config, changes)
            return asdict(self._config)

    def reset_strategy_config(self):
        """Restore the constructor defaults for future drafts."""
        with self._lock:
            self._config = self._initial
            return asdict(self._config)

    def build_strategy(self, name, symbol, **overrides):
        """Freeze the current settings with optional changes for this draft only."""
        with self._lock:
            config = _updated(self._config, overrides)
        return OptionStrategy(name, symbol, config)

    def build_multileg_strategy(self, name, symbol, *, legs, **overrides):
        """Validate the entire named basket before returning a draft."""
        if not isinstance(legs, Mapping) or len(legs) < 2:
            raise ValidationError("Supply at least two named option legs.")
        return self._custom_basket(self.build_strategy(name, symbol, **overrides), legs)

    def custom_strategy(self, symbol, *, legs=None, name=None, **overrides):
        """Create a custom draft from named terms or an ordered iterable of option legs.

        Omit legs for an empty draft. Dictionary terms inherit strategy defaults.
        Explicit OptionLeg instances retain their own lots and expiry.
        """
        if name is None:
            name = f"{normalize(symbol)} Custom Strategy"
        draft = self.build_strategy(name, symbol, **overrides)
        if legs is None:
            return draft
        return self._custom_basket(draft, legs)

    @staticmethod
    def _custom_basket(draft, legs):
        if isinstance(legs, Mapping):
            basket = tuple(_make_leg(label, terms, draft.config) for label, terms in legs.items())
        elif isinstance(legs, Iterable) and not isinstance(legs, (str, bytes, set, frozenset)):
            basket = tuple(_custom_leg(item, index, draft.config)
                           for index, item in enumerate(legs, start=1))
        else:
            raise ValidationError("Supply named legs or an ordered iterable of option specifications.")
        if not basket:
            raise ValidationError("Supply at least one leg or omit legs to start an empty draft.")
        return replace(draft, legs=basket)

    def synthetic_futures(self, symbol, *, direction="LONG", strike="ATM", name=None, **overrides):
        """Match a call with an opposite put at one strike and expiry. Direction follows the call."""
        return self._pair("SYNTHETIC_FUTURES", symbol, direction, name, strike, strike, 1, overrides)

    def straddle(self, symbol, *, direction="LONG", strike="ATM", name=None, **overrides):
        """Plan a matched call and put. No quotes, positions or orders are created."""
        return self._pair("STRADDLE", symbol, direction, name, strike, strike, 1, overrides)

    def strangle(self, symbol, *, direction="LONG", steps=1, call_strike=None, put_strike=None,
                 name=None, **overrides):
        """Plan two OTM options or an explicit lower put and higher call."""
        if type(steps) is not int or steps < 1:
            raise ValidationError("Use positive whole strike steps.")
        if call_strike is None and put_strike is None:
            call_strike = put_strike = "OTM"
        else:
            if call_strike is None or put_strike is None or steps != 1:
                raise ValidationError("Supply both fixed strikes without a custom step count.")
            call_strike, put_strike = _number(call_strike), _number(put_strike)
        return self._pair("STRANGLE", symbol, direction, name, call_strike, put_strike, steps, overrides)

    def _pair(self, kind, symbol, direction, name, call, put, steps, overrides):
        if not isinstance(direction, str) or direction.strip().upper() not in ("LONG", "SHORT"):
            raise ValidationError("Choose LONG or SHORT.")
        direction = direction.strip().upper()
        if name is None:
            name = f"{normalize(symbol)} {direction.title()} {kind.replace('_', ' ').title()}"
        draft = self.build_strategy(name, symbol, **overrides)
        put_direction = direction
        if kind == "SYNTHETIC_FUTURES":
            put_direction = "SHORT" if direction == "LONG" else "LONG"
        terms = dict(steps=steps, lots=draft.config.lots, expiry=draft.config.expiry)
        legs = (OptionLeg("call", "CE", direction, strike=call, **terms),
                OptionLeg("put", "PE", put_direction, strike=put, **terms))
        if kind == "SYNTHETIC_FUTURES" and direction == "SHORT":
            legs = legs[::-1]  # Keep the purchased option first in both baskets.
        return replace(draft, legs=legs, strategy_type=kind)

    def iron_condor(self, symbol, *, short_steps=1, wing_steps=1, short_delta=None,
                    hedge_distance=None, tolerance=None, strikes=None, name=None, **overrides):
        """Plan a short put and call protected by a lower put and a higher call."""
        if any(type(n) is not int or n < 1 for n in (short_steps, wing_steps)):
            raise ValidationError("Use positive whole short_steps and wing_steps.")
        if name is None:
            name = f"{normalize(symbol)} Iron Condor"
        draft = self.build_strategy(name, symbol, **overrides)
        if strikes is not None:
            if (not isinstance(strikes, (list, tuple)) or len(strikes) != 4
                    or short_steps != 1 or wing_steps != 1 or short_delta is not None
                    or hedge_distance is not None or tolerance is not None):
                raise ValidationError("Supply four fixed strikes without automatic selection settings.")
            specs = [dict(strike=_number(k)) for k in strikes]
        else:
            if short_delta is None:
                if tolerance is not None:
                    raise ValidationError("Tolerance requires short_delta.")
                inner = dict(strike="OTM", steps=short_steps)
            else:
                if short_steps != 1:
                    raise ValidationError("Choose short_delta or custom short_steps.")
                inner = dict(strike="DELTA", delta=short_delta, tolerance=tolerance)
            wing = dict(strike="WING", steps=wing_steps, hedge_distance=hedge_distance)
            specs = [wing, inner, inner, wing]
        return self._iron(draft, "IRON_CONDOR", specs)

    def iron_butterfly(self, symbol, *, strike="ATM", wing_steps=1, hedge_distance=None,
                       strikes=None, name=None, **overrides):
        """Plan a short straddle protected by a lower put and a higher call."""
        if type(wing_steps) is not int or wing_steps < 1:
            raise ValidationError("Use positive whole wing_steps.")
        if name is None:
            name = f"{normalize(symbol)} Iron Butterfly"
        draft = self.build_strategy(name, symbol, **overrides)
        atm = isinstance(strike, str) and strike.strip().upper() == "ATM"
        if strikes is not None:
            if (not isinstance(strikes, (list, tuple)) or len(strikes) != 3 or not atm
                    or wing_steps != 1 or hedge_distance is not None):
                raise ValidationError("Supply three fixed strikes without automatic selection settings.")
            low, centre, high = map(_number, strikes)
            specs = [dict(strike=k) for k in (low, centre, centre, high)]
        else:
            inner = dict(strike="ATM" if atm else _number(strike))
            wing = dict(strike="WING", steps=wing_steps, hedge_distance=hedge_distance)
            specs = [wing, inner, inner, wing]
        return self._iron(draft, "IRON_BUTTERFLY", specs)

    @staticmethod
    def _iron(draft, kind, specs):
        legs = tuple(OptionLeg(label, side, direction, expiry=draft.config.expiry,
                               lots=draft.config.lots, **terms)
                     for (label, side, direction), terms in zip(_IRON_LEGS, specs, strict=True))
        return replace(draft, legs=legs, strategy_type=kind)

    def vertical_spread(self, symbol, *, direction="BULL_CALL", long_strike="ATM", steps=1,
                        width=None, strikes=None, name=None, **overrides):
        """Plan a bull call or bear put debit spread. Fixed pairs are lower strike first."""
        return self._vertical(symbol, _DEBITS, direction, long_strike, steps, width, strikes, name, overrides)

    def credit_spread(self, symbol, *, direction="BULL_PUT", short_strike="ATM", steps=1,
                      width=None, strikes=None, name=None, **overrides):
        """Plan a bull put or bear call credit spread with the protective purchase first."""
        return self._vertical(symbol, _CREDITS, direction, short_strike, steps, width, strikes, name, overrides)

    def ratio_spread(self, symbol, *, instrument="CE", direction="RATIO", ratio=(1, 2),
                     strike="ATM", steps=1, width=None, strikes=None, name=None, **overrides):
        """Plan a front ratio or backspread. The ratio is reference lots then outer lots."""
        side = instrument.strip().upper() if isinstance(instrument, str) else ""
        product = {"CE": "CALL", "CALL": "CALL", "PE": "PUT", "PUT": "PUT"}.get(side)
        if not product:
            raise ValidationError("Use CE or PE for a ratio spread.")
        direction = direction.strip().upper() if isinstance(direction, str) else ""
        if direction not in ("RATIO", "BACKSPREAD"):
            raise ValidationError("Choose RATIO or BACKSPREAD.")
        if (not isinstance(ratio, (tuple, list)) or len(ratio) != 2
                or any(type(n) is not int for n in ratio) or not 0 < ratio[0] < ratio[1]):
            raise ValidationError("Use increasing positive whole lot counts such as (1, 2).")
        kind = f"{product}_{direction}"
        if name is None:
            label = "Ratio Spread" if direction == "RATIO" else "Backspread"
            name = f"{normalize(symbol)} {product.title()} {label}"
        choices = _RATIOS if direction == "RATIO" else _BACKSPREADS
        return self._vertical(symbol, choices, kind, strike, steps, width, strikes, name, overrides, ratio)

    def _vertical(self, symbol, choices, direction, reference, steps, width, strikes, name, overrides,
                  ratio=(1, 1)):
        if not isinstance(direction, str) or direction.strip().upper() not in choices:
            raise ValidationError("Choose " + " or ".join(choices) + ".")
        kind = direction.strip().upper()
        side = choices[kind]
        suffix = "call" if side == "CE" else "put"
        if type(steps) is not int or steps < 1:
            raise ValidationError("Use positive whole strike steps.")
        if name is None:
            name = f"{normalize(symbol)} {kind.replace('_', ' ').title()} Spread"
        draft = self.build_strategy(name, symbol, **overrides)
        config = draft.config
        atm = isinstance(reference, str) and reference.strip().upper() == "ATM"
        if strikes is not None:
            if (not isinstance(strikes, (list, tuple)) or len(strikes) != 2
                    or not atm or steps != 1 or width is not None):
                raise ValidationError("Supply two increasing strikes without automatic selection settings.")
            low, high = map(_number, strikes)
            anchor, wing = (low, high) if side == "CE" else (high, low)
        else:
            anchor = "ATM" if atm else _number(reference)
            wing = "WING"
        inner = dict(strike=anchor, lots=config.lots * ratio[0])
        outer = dict(strike=wing, lots=config.lots * ratio[1], steps=steps, hedge_distance=width)
        buy, sell = (outer, inner) if _short_anchor(kind) else (inner, outer)
        legs = (
            OptionLeg(f"long_{suffix}", side, "LONG", expiry=config.expiry, **buy),
            OptionLeg(f"short_{suffix}", side, "SHORT", expiry=config.expiry, **sell),
        )
        return replace(draft, legs=legs, strategy_type=kind)

    def calendar_spread(self, symbol, *, instrument="CE", direction="LONG", near_expiry=None,
                        far_expiry="NEXT", strike="ATM", strikes=None, name=None, **overrides):
        """Plan a calendar or diagonal. Direction denotes the far leg, strikes are near then far."""
        if near_expiry is not None:
            if "expiry" in overrides:
                raise ValidationError("Choose either near_expiry or expiry.")
            overrides["expiry"] = near_expiry
        if not isinstance(direction, str) or direction.strip().upper() not in ("LONG", "SHORT"):
            raise ValidationError("Choose LONG or SHORT for the far option.")
        direction = direction.strip().upper()
        atm = isinstance(strike, str) and strike.strip().upper() == "ATM"
        if strikes is None:
            near = far = "ATM" if atm else _number(strike)
        else:
            if not atm or not isinstance(strikes, (list, tuple)) or len(strikes) != 2:
                raise ValidationError("Supply strikes=[near, far] without a separate strike.")
            near, far = map(_number, strikes)
        kind = "CALENDAR" if near == far else "DIAGONAL"
        if name is None:
            name = f"{normalize(symbol)} {direction.title()} {kind.title()} Spread"
        draft = self.build_strategy(name, symbol, **overrides)
        config = draft.config
        legs = (
            OptionLeg("near", instrument, "SHORT" if direction == "LONG" else "LONG",
                      expiry=config.expiry, strike=near, lots=config.lots),
            OptionLeg("far", instrument, direction, expiry=far_expiry, strike=far, lots=config.lots),
        )
        return replace(draft, legs=legs, strategy_type=kind)

    def covered_call(self, symbol, *, stock_entry, shares=None, strike="ATM", steps=1, name=None, **overrides):
        """Model existing NSE shares and one short call per matching lot."""
        return self._stock_plan("COVERED_CALL", symbol, stock_entry, shares, strike, steps, name, overrides)

    def protective_put(self, symbol, *, stock_entry, shares=None, strike="ATM", steps=1, name=None, **overrides):
        """Model existing NSE shares and one long put per matching lot."""
        return self._stock_plan("PROTECTIVE_PUT", symbol, stock_entry, shares, strike, steps, name, overrides)

    def _stock_plan(self, kind, symbol, stock_entry, shares, strike, steps, name, overrides):
        overrides.setdefault("exchange", "NSE")
        if name is None:
            name = f"{normalize(symbol)} {kind.replace('_', ' ').title()}"
        draft = self.build_strategy(name, symbol, **overrides)
        label, instrument, direction = _STOCK_PLANS[kind]
        leg = OptionLeg(label, instrument, direction, strike=strike, steps=steps,
                        lots=draft.config.lots, expiry=draft.config.expiry)
        return replace(draft, strategy_type=kind, legs=(leg,), stock_entry=stock_entry, shares=shares)
