"""Position-wide protective exits for the single-instrument OHLC simulator."""
from dataclasses import dataclass, replace
from decimal import Decimal

from ..charges import _amount
from ..exceptions import ValidationError
from ..indicators import _period


@dataclass(frozen=True)
class ExitRules:
    stop: tuple | None = None
    target: tuple | None = None
    trail: tuple | None = None
    breakeven: tuple | None = None
    same_bar: str = "STOP_FIRST"

    @property
    def active(self):
        return any((self.stop, self.target, self.trail, self.breakeven))


def _distance(**options):
    selected = [(key, value) for key, value in options.items() if value is not None]
    if len(selected) != 1:
        raise ValidationError(f"Specify exactly one of {', '.join(options)}.")
    key, value = selected[0]
    amount = _amount(value, key, positive=True)
    if key == "percent" and amount >= 100:
        raise ValidationError("Use a percentage below 100.")
    return key, amount


class ExitSettings:
    def set_stoploss(self, *, points=None, percent=None, atr_multiplier=None, atr_period=14):
        kind, value = _distance(points=points, percent=percent, atr_multiplier=atr_multiplier)
        with self._lock:
            self._exits = replace(self._exits, stop=(kind, value, _period(atr_period)))

    def set_target(self, *, points=None, percent=None, risk_reward=None):
        rule = _distance(points=points, percent=percent, risk_reward=risk_reward)
        with self._lock:
            if rule[0] == "risk_reward" and self._exits.stop is None:
                raise ValidationError("Configure a stop-loss before a risk-reward target.")
            self._exits = replace(self._exits, target=rule)

    def set_trailing_stoploss(self, *, points=None, percent=None):
        with self._lock:
            self._exits = replace(self._exits, trail=_distance(points=points, percent=percent))

    def set_breakeven(self, *, points=None, percent=None):
        with self._lock:
            self._exits = replace(self._exits, breakeven=_distance(points=points, percent=percent))

    def set_exit_policy(self, *, same_bar="STOP_FIRST"):
        if not isinstance(same_bar, str) or same_bar.upper() not in ("STOP_FIRST", "TARGET_FIRST"):
            raise ValidationError("Use STOP_FIRST or TARGET_FIRST.")
        with self._lock:
            self._exits = replace(self._exits, same_bar=same_bar.upper())

    def clear_exit_rules(self):
        with self._lock:
            self._exits = ExitRules()


def _offset(rule, price, scale=None):
    kind, amount = rule[:2]
    if kind == "percent":
        return price * amount / 100
    if kind in ("risk_reward", "atr_multiplier"):
        return scale * amount
    return amount


class ProtectiveExits:
    def get_exit_levels(self):
        """Return the current stop and target for the next price observation."""
        return dict(stoploss=self._stop, target=self._target, stop_reason=self._reason)

    def _clear_levels(self):
        self._stop = self._target = self._reason = None

    def _tighten(self, level, reason):
        if self._stop is None or (level - self._stop) * self._net > 0:
            self._stop, self._reason = level, reason

    def _can_arm(self, entry, quantity):
        if self._atr is not None and not self._atr.iat[self._position] > 0:
            return False
        if entry <= 0:
            return False
        stop, target = self._levels(entry, quantity)
        trail = None
        if self._rules.trail:
            trail = entry - (1 if quantity > 0 else -1) * _offset(self._rules.trail, entry)
        return all(level is None or 0 < level < 10**18 for level in (stop, target, trail))

    def _levels(self, entry, quantity):
        direction = 1 if quantity > 0 else -1
        rules = self._rules
        stop = target = risk = None
        if rules.stop:
            atr = Decimal(str(self._atr.iat[self._position])) if self._atr is not None else None
            risk = _offset(rules.stop, entry, atr)
            stop = entry - direction * risk
        if rules.target:
            target = entry + direction * _offset(rules.target, entry, risk)
        return stop, target

    def _arm(self, old, when):
        if not self._net:
            self._clear_levels()
            return
        if old * self._net > 0 and abs(self._net) <= abs(old):
            return  # Partial reduction keeps the original levels.
        if old * self._net <= 0:
            self._clear_levels()
        self._armed_at = self._target_at = when
        stop, self._target = self._levels(self._average, self._net)
        if stop is not None:
            self._tighten(stop, "STOPLOSS")
        if self._rules.trail:
            direction = 1 if self._net > 0 else -1
            self._tighten(self._average - direction * _offset(self._rules.trail, self._average),
                          "TRAILING_STOPLOSS")

    def _protect(self, start, opening, high, low):
        """Opening gaps take priority over ambiguous high/low ordering."""
        long = self._net > 0
        adverse, favorable = (low, high) if long else (high, low)
        direction = 1 if long else -1

        def hit(price, level, side, inclusive=True):
            if level is None:
                return False
            delta = (price - level) * side
            return delta >= 0 if inclusive else delta > 0

        gap_stop = hit(opening, self._stop, -direction)
        gap_target = hit(opening, self._target, direction, self._touch)
        stop = hit(adverse, self._stop, -direction)
        target = hit(favorable, self._target, direction, self._touch)
        if stop or target:
            stopped = gap_stop or (not gap_target and stop and
                                   (not target or self._rules.same_bar == "STOP_FIRST"))
            level = self._stop if stopped else self._target
            reason = self._reason if stopped else "TARGET"
            gap = gap_stop or gap_target
            side = "SELL" if long else "BUY"
            # Materialize only the winning exit. The other level dies with the position.
            key = self._submit(side, abs(self._net), "STOP_MARKET" if stopped else "LIMIT",
                               None if stopped else level, level if stopped else None, "GTC")
            order = self._pending[key]
            order.update(exit_reason=reason, triggered=stopped, submitted_at=self._armed_at if stopped else self._target_at)
            self._fill(order, opening if gap else level, start if gap else self.current_time, gap)
            # A pending close must not reopen the position in the opposite direction.
            for key, other in list(self._pending.items()):
                if other["transaction_type"] == side:
                    other["status"] = "CANCELLED"
                    del self._pending[key]
            return

        rules = self._rules
        previous = self._stop
        if rules.breakeven and (favorable - self._average) * direction >= _offset(
                rules.breakeven, self._average):
            self._tighten(self._average, "BREAKEVEN")
        if rules.trail:
            self._tighten(favorable - direction * _offset(rules.trail, favorable), "TRAILING_STOPLOSS")
        if self._stop != previous:
            self._armed_at = self.current_time
