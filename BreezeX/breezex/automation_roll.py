"""Trigger and resolve a same-underlying PAPER basket replacement."""
from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta
from decimal import Decimal

from . import trading_calendar as calendar
from .automation_fno import Route
from .automation_hedge import HEDGE
from .exceptions import ValidationError
from .instrument_frame import _frame
from .option_selection import active_expiries
from .pricing import _number


@dataclass(frozen=True, slots=True)
class RollPolicy:
    strike_move: Decimal | None
    rollover_days: int | None
    rollover_time: time
    max_rolls: int
    cooldown_seconds: int
    anchor: Decimal | None = None
    count: int = 0
    last_roll: datetime | None = None

    adjustments: tuple = ()
    reentry_after: tuple = ()
    last_exit_reason: str | None = None

    @classmethod
    def for_adjustments(cls, basket, rules, reentry_after, max_adjustments, cooldown_seconds):
        if not isinstance(rules, dict) or not rules or not rules.keys() <= {"UP", "DOWN"}:
            raise ValidationError("Supply UP and/or DOWN adjustment rules.")
        allowed = ("SIGNAL", "STOPLOSS", "TRAILING_STOPLOSS", "TARGET", "PREMIUM_STOPLOSS",
                   "PREMIUM_TARGET", "LEG_STOPLOSS", "LEG_TARGET")
        if not isinstance(reentry_after, (list, tuple)) or any(r not in allowed for r in reentry_after):
            raise ValidationError("Supply a list of permitted signal or protection exit reasons.")
        parsed = []
        for direction, rule in rules.items():
            if not isinstance(rule, dict) or set(rule) != {"move", "shifts"}:
                raise ValidationError("Each adjustment needs move and shifts.")
            shifts = rule["shifts"]
            if not isinstance(shifts, dict) or not shifts:
                raise ValidationError("Specify strike shifts by leg name.")
            offsets = {}
            for name, value in shifts.items():
                name = basket.leg_name(name)
                if name in offsets:
                    raise ValidationError("Specify each leg once.")
                raw = str(value)
                offsets[name] = -_number(raw[1:]) if raw.startswith("-") else _number(value)
            parsed.append((direction, _number(rule["move"]), tuple(offsets.items())))
        policy = cls.configure(None, None, "14:30", max_adjustments, cooldown_seconds, adjustments=tuple(parsed))
        return replace(policy, reentry_after=tuple(reentry_after))

    @classmethod
    def configure(cls, strike_move, rollover_days, rollover_time, max_rolls, cooldown_seconds, *, adjustments=()):
        if strike_move is None and rollover_days is None and not adjustments:
            raise ValidationError("Specify strike_move or rollover_days.")
        if rollover_days is not None and (type(rollover_days) is not int or not 0 <= rollover_days <= 365):
            raise ValidationError("Use 0 to 365 calendar days before expiry.")
        if type(max_rolls) is not int or max_rolls < 1 or type(cooldown_seconds) is not int or cooldown_seconds < 0:
            raise ValidationError("Use a positive roll count and nonnegative whole cooldown seconds.")
        try:
            clock = time.fromisoformat(rollover_time)
            if clock.strftime("%H:%M") != rollover_time:
                raise ValueError
        except (TypeError, ValueError):
            raise ValidationError("Use HH:MM in IST for rollover_time.") from None
        return cls(None if strike_move is None else _number(strike_move), rollover_days, clock,
                   max_rolls, cooldown_seconds, adjustments=adjustments)

    def reset(self, reason=None):
        return replace(self, anchor=None, count=0, last_roll=None, last_exit_reason=reason)

    def spot(self, client, definition, now):
        if self.strike_move is None and not self.adjustments:
            return None
        limit = min(5, definition.config.max_age_seconds)
        tick = client.get_cached_tick(definition.symbol, max_age_seconds=limit)
        stamp = tick.get("last_trade_time") if tick else None
        if (not isinstance(stamp, datetime) or stamp.utcoffset() is None
                or not 0 <= (now - stamp).total_seconds() <= limit):
            raise ValidationError("STALE_ROLL_SPOT")
        return _number(tick.get("ltp"))

    def proposal(self, basket, definition, now, *, preview=False, direction=None):
        if direction is not None and (direction not in ("UP", "DOWN") or preview or (self.strike_move is None and not self.adjustments)):
            raise ValidationError("Use UP or DOWN with a strike rule and no expiry preview.")
        if preview and self.rollover_days is None:
            raise ValidationError("Configure rollover_days for an expiry preview.")
        if not basket.active or self.count >= self.max_rolls:
            return None
        if self.last_roll and (now - self.last_roll).total_seconds() < self.cooldown_seconds:
            return None
        client = basket.client
        options = {p.name: p for p in basket.active if not basket.hedge or p.name != HEDGE}
        if len(options) != len(basket.legs):
            return None  # Never recreate an individually closed leg.
        contract = next(iter(options.values())).contract
        expiry = contract.expiry
        if not calendar.is_market_open(now, "NFO", index_expiry=expiry if contract.index else None):
            return None
        if now.date() > expiry or (now.date() == expiry and now.time() >= calendar.session_close(
                expiry, "NFO", expiry if contract.index else None)):
            raise ValidationError("ROLL_EXPIRY_CLOSED")
        due = self.rollover_days is not None and now >= datetime.combine(
            expiry - timedelta(days=self.rollover_days), self.rollover_time, calendar.IST)
        spot = self.spot(client, definition, now)
        shift = Decimal(0)
        hedge = basket.hedge.reset() if basket.hedge else None
        offsets = {}
        if self.adjustments:
            for side, threshold, shifts in self.adjustments:
                distance = spot - self.anchor if side == "UP" else self.anchor - spot
                if direction == side or (direction is None and distance >= threshold):
                    offsets = dict(shifts)
                    reason = "ADJUST_" + side
                    break
            else:
                return None
        elif direction:
            shift = self.strike_move if direction == "UP" else -self.strike_move
            reason = "STRIKE_ROLL"
        elif due or preview:
            frame = _frame(client._instrument_dir)
            rows = frame[(frame.exchange == "NFO") & (frame.stock_code == client._code(definition.symbol))]
            def next_date(kind, after):
                dates = active_expiries(rows[rows.instrument_type == kind], now, contract.index)
                result = next((day for day in dates if day > after), None)
                if result is None:
                    raise ValidationError("NO_LATER_" + kind + "_EXPIRY")
                return result
            expiry = next_date("OPTION", expiry)
            if hedge and hedge.contract.expiry < expiry:
                future = next_date("FUTURE", expiry - timedelta(days=1))
                hedge = replace(hedge, contract=Route.configure("FUT", future, None, 1, 1).resolve(client, definition))
            reason = "EXPIRY_ROLLOVER"
        elif self.strike_move and abs(spot - self.anchor) >= self.strike_move:
            shift = self.strike_move if spot > self.anchor else -self.strike_move
            reason = "STRIKE_ROLL"
        else:
            return None
        legs = tuple(replace(leg, route=replace(leg.route, expiry=expiry, steps=1,
                        strike=options[leg.name].contract.strike + offsets.get(leg.name, shift))) for leg in basket.legs)
        candidate = replace(basket, legs=legs, active=(), hedge=hedge)
        positions = candidate.resolve(definition)
        if any(p.units != options[p.name].units for p in positions):
            raise ValidationError("ROLL_LOT_SIZE_CHANGED")
        return reason, candidate, positions, spot
