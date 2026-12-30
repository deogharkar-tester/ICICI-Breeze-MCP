"""Engine-local PAPER limits. Callers hold the strategy registry lock."""
from dataclasses import asdict, dataclass
from decimal import Decimal

from . import trading_calendar as calendar
from .capital import _paise
from .exceptions import BreezeXError, ValidationError
from .trade_limits import _count
from .pricing import _number


@dataclass(frozen=True)
class Limits:
    max_loss: Decimal | None
    max_profit: Decimal | None
    max_drawdown: Decimal | None
    max_exposure: Decimal | None
    max_positions: int | None
    exit_on_breach: bool

    @classmethod
    def build(cls, *, max_loss=None, max_profit=None, max_drawdown=None, max_exposure=None,
              max_positions=None, exit_on_breach=False):
        amounts = [None if n is None else Decimal(_paise(n)) / 100
                   for n in (max_loss, max_profit, max_drawdown, max_exposure)]
        if type(exit_on_breach) is not bool or any(n == 0 for n in amounts):
            raise ValidationError("Use positive INR limits and boolean exit_on_breach.")
        if max_positions is not None:
            max_positions = _count(max_positions)
        if not any(amounts) and max_positions is None:
            raise ValidationError("Supply at least one risk limit.")
        return cls(*amounts, max_positions, exit_on_breach)


def _inventory(book, day, owners, key):
    """Attribute reductions, including manual exits, to the position's opening order."""
    realized = Decimal(0)
    positions = {}
    carried = False
    for row in book.journal:
        symbol = row["tradingsymbol"]
        today = row["timestamp"].date() == day
        if key is not None:
            if symbol not in positions and owners.get(row["order_id"]) != key:
                continue
            if row["event"] in ("ADD", "REVERSE") and today and owners.get(row["order_id"]) != key:
                raise ValidationError("POSITION_CHANGED")
        if today:
            if symbol in positions and positions[symbol][2] != day:
                carried = True
            realized += row["realized_pnl"]
        if row["net_quantity"]:
            positions[symbol] = row["net_quantity"], row["average_after"], row["timestamp"].date()
        else:
            positions.pop(symbol, None)
    return realized, positions, carried or any(pos[2] != day for pos in positions.values())


class RiskGuard:
    def __init__(self, client, limits):
        self.client = client
        self.limits = limits
        self.day = None
        self.peak = Decimal(0)
        self.breach = None

    def observe(self, owners, key, extra=0, legs=0):
        client = self.client
        limits = self.limits
        with client._mode_lock, client._stream.ticks.condition:
            if client.get_trading_mode() != "PAPER":
                raise ValidationError("Strategy risk controls require PAPER mode.")
            now = calendar._now()
            if self.day != now.date():
                self.day, self.peak, self.breach = now.date(), Decimal(0), None
            pnl = exposure = unrealized = realized = None
            count = None
            unavailable = None
            try:
                realized, positions, carried = _inventory(client._stream.ticks.paper, self.day, owners, key)
                count = len(positions)
                gross = floating = Decimal(0)
                for symbol, (units, basis, _) in positions.items():
                    tick = client.get_cached_tick(symbol, max_age_seconds=5)
                    stamp = tick.get("last_trade_time") if tick else None
                    if not stamp or not 0 <= (now - stamp).total_seconds() <= 5:
                        raise ValidationError("STALE_QUOTE")
                    try:
                        price = _number(tick.get("ltp"))
                    except ValidationError:
                        raise ValidationError("INVALID_QUOTE") from None
                    gross += abs(units) * price
                    floating += units * (price - basis)
                exposure = gross
                if carried:
                    raise ValidationError("CARRIED_POSITION")
                unrealized = floating
                pnl = realized + floating
            except BreezeXError as exc:
                unavailable = str(exc)
            if pnl is not None:
                self.peak = max(self.peak, pnl)
                if not self.breach:
                    if limits.max_loss and pnl <= -limits.max_loss:
                        self.breach = "MAX_LOSS"
                    elif limits.max_profit and pnl >= limits.max_profit:
                        self.breach = "MAX_PROFIT"
                    elif limits.max_drawdown and self.peak - pnl >= limits.max_drawdown:
                        self.breach = "MAX_DRAWDOWN"
            reason = self.breach
            if not reason and limits.max_positions and count is not None and count + legs > limits.max_positions:
                reason = "MAX_POSITIONS"
            if not reason and limits.max_exposure and exposure is not None and exposure + extra > limits.max_exposure:
                reason = "MAX_EXPOSURE"
            if not reason and unavailable and (
                    count is None or (limits.max_exposure and exposure is None)
                    or limits.max_loss or limits.max_profit or limits.max_drawdown):
                reason = unavailable
            return dict(session=self.day, limits=asdict(limits), realized_pnl=realized,
                        unrealized_pnl=unrealized, gross_pnl=pnl, peak_pnl=self.peak,
                        drawdown=None if pnl is None else self.peak - pnl, exposure=exposure,
                        positions=count, breach=self.breach, blocked_reason=reason, unavailable=unavailable)


class StrategyRiskMixin:
    def set_portfolio_risk(self, client, **limits):
        """Apply limits to the entire PAPER book used by this engine."""
        return self._set_risk(None, client, limits)

    def set_strategy_risk(self, name, **limits):
        """Apply limits to fills attributed to one bound PAPER strategy."""
        with self._lock:
            record = self._registration(name)
            if not record.execution:
                raise ValidationError("Bind PAPER execution before setting strategy risk.")
            return self._set_risk(record.definition.name.casefold(), record.execution.client, limits)

    def _set_risk(self, key, client, options):
        from .client import BreezeX
        if not isinstance(client, BreezeX) or client.get_trading_mode() != "PAPER":
            raise ValidationError("Supply a PAPER client.")
        try:
            limits = Limits.build(**options)
        except TypeError:
            raise ValidationError("Unknown risk setting.") from None
        with self._lock:
            if key is None and any(r.execution and r.execution.client is not client
                                   for r in self._strategies.values()):
                raise ValidationError("Portfolio risk requires one shared PAPER client.")
            self._track_paper(client)
            old = self._risk_guards.get(key)
            if old and old.client is not client:
                raise ValidationError("Clear the previous risk binding first.")
            guard = old or RiskGuard(client, limits)
            guard.limits = limits
            self._risk_guards[key] = guard
            status = guard.observe(self._entry_owners, key)
            self._checkpoint()
            return status

    def get_risk_status(self, name=None):
        """Observe one strategy or, without a name, the portfolio."""
        with self._lock:
            key = None if name is None else self._registration(name).definition.name.casefold()
            guard = self._risk_guards.get(key)
            if guard:
                return self._observe_risk(guard, key)

    def _observe_risk(self, guard, key, exposure=0, legs=0):
        previous = guard.day, guard.peak, guard.breach
        status = guard.observe(self._entry_owners, key, exposure, legs)
        if previous != (guard.day, guard.peak, guard.breach):
            self._checkpoint()
        return status

    def clear_risk_limits(self, name=None):
        with self._lock:
            key = None if name is None else self._registration(name).definition.name.casefold()
            guard = self._risk_guards.get(key)
            if guard and guard.day == calendar._now().date() and guard.breach:
                raise ValidationError("A breached daily limit remains locked until the next IST day.")
            self._risk_guards.pop(key, None)
            self._checkpoint()

    def _check_risk(self, key, *, exposure=0, legs=0):
        block = exit_reason = None
        for scope, label in ((None, "PORTFOLIO"), (key, "STRATEGY")):
            guard = self._risk_guards.get(scope)
            if guard:
                status = self._observe_risk(guard, scope, exposure, legs)
                if status["blocked_reason"] and not block:
                    block = label + "_" + status["blocked_reason"]
                if guard.breach and guard.limits.exit_on_breach and not exit_reason:
                    exit_reason = label + "_" + guard.breach
        return block, exit_reason
