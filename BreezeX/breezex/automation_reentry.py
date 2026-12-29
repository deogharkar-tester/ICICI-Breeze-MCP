"""Per-registration entry limits and fill history for PAPER automation."""
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

from .exceptions import ValidationError
from .trade_limits import _count


@dataclass(frozen=True, slots=True)
class Reentry:
    allow_reentry: bool = True
    cooldown_seconds: int = 0
    max_trades: int | None = None
    entry_day: date | None = None
    entries: int = 0
    last_exit: datetime | None = None

    def configure(self, allow_reentry, cooldown_seconds, max_trades):
        if type(allow_reentry) is not bool:
            raise ValidationError("Use a boolean allow_reentry.")
        if type(cooldown_seconds) is not int or not 0 <= cooldown_seconds <= 86400:
            raise ValidationError("Use an integer cooldown_seconds between 0 and 86400.")
        return replace(self, allow_reentry=allow_reentry, cooldown_seconds=cooldown_seconds,
                       max_trades=None if max_trades is None else _count(max_trades))

    def count(self, now):
        return self.entries if self.entry_day == now.date() else 0

    def entered(self, when):
        return replace(self, entry_day=when.date(), entries=self.count(when) + 1)

    def exited(self, when):
        return replace(self, last_exit=when)

    def snapshot(self, now):
        count = self.count(now)
        until = self.last_exit + timedelta(seconds=self.cooldown_seconds) if self.last_exit else None
        reason = None
        if self.max_trades is not None and count >= self.max_trades:
            reason = "MAX_TRADES"
        elif not self.allow_reentry and (count or (self.last_exit and self.last_exit.date() == now.date())):
            reason = "REENTRY_DISABLED"
        elif until and now < until:
            reason = "COOLDOWN"
        return dict(allow_reentry=self.allow_reentry, cooldown_seconds=self.cooldown_seconds,
                    max_trades=self.max_trades, session=now.date(), trades_today=count,
                    last_exit_at=self.last_exit, cooldown_until=until, blocked_reason=reason)
