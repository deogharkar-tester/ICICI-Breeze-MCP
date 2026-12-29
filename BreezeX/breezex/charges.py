"""Explicit, per-execution INR charge estimates without a hard-coded broker plan."""
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from numbers import Integral

from .exceptions import ValidationError

_COMPONENTS = ("brokerage", "exchange_fee", "sebi_fee", "stt", "stamp_duty", "gst", "other_charges")


def _amount(value, field, *, percent=False, positive=False):
    if isinstance(value, (str, int, float, Decimal)) and not isinstance(value, bool):
        try:
            number = Decimal(str(value))
            if (number.is_finite() and 0 <= number < 10**18 and (not positive or number > 0)
                    and (not percent or number <= 100)):
                return number
        except InvalidOperation:
            pass
    raise ValidationError(f"Invalid {field}.")


def _money(value):
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _total(charges):
    if isinstance(charges, Mapping):
        if "total_charges" not in charges:
            raise ValidationError("Supply a charge estimate or total INR charges.")
        charges = charges["total_charges"]
    return _money(_amount(charges, "total charges"))


def _decimal_charges(*, transaction_type, quantity, price, brokerage, exchange_pct,
                      sebi_pct, stt_pct, stamp_duty_pct, gst_pct, other_charges=0,
                      allow_zero_turnover=False):
    """Estimate one executed side using explicit percentage points and rupee brokerage."""
    if not isinstance(transaction_type, str) or transaction_type.upper() not in ("BUY", "SELL"):
        raise ValidationError("Use BUY or SELL.")
    if isinstance(quantity, bool) or not isinstance(quantity, Integral) or not 0 < quantity < 10**18:
        raise ValidationError("Supply positive integer units.")
    with localcontext() as ctx:
        ctx.prec = 64
        turnover = _money(_amount(price, "price", positive=not allow_zero_turnover) * int(quantity))
        if (not turnover and not allow_zero_turnover) or turnover >= 10**18:
            raise ValidationError("Invalid turnover.")

        def fee(rate, field):
            return _money(turnover * _amount(rate, field, percent=True) / 100)

        broker = _money(_amount(brokerage, "brokerage"))
        exchange = fee(exchange_pct, "exchange rate")
        sebi = fee(sebi_pct, "SEBI rate")
        stt = fee(stt_pct, "side-specific STT rate")
        stamp = fee(stamp_duty_pct, "stamp duty rate")
        if transaction_type.upper() == "SELL":
            stamp = Decimal(0)
        gst = _money((broker + exchange + sebi) * _amount(gst_pct, "GST rate", percent=True) / 100)
        other = _money(_amount(other_charges, "other charges"))
        parts = dict(zip(_COMPONENTS, (broker, exchange, sebi, stt, stamp, gst, other)))
        return dict(turnover=turnover, **parts, total_charges=sum(parts.values()))


class ChargesMixin:
    @staticmethod
    def calculate_charges(*, transaction_type, quantity, price, brokerage, exchange_pct,
                          sebi_pct, stt_pct, stamp_duty_pct, gst_pct, other_charges=0):
        """Estimate one executed side using explicit percentage points and rupee brokerage."""
        values = _decimal_charges(transaction_type=transaction_type, quantity=quantity, price=price,
                                  brokerage=brokerage, exchange_pct=exchange_pct, sebi_pct=sebi_pct,
                                  stt_pct=stt_pct, stamp_duty_pct=stamp_duty_pct, gst_pct=gst_pct,
                                  other_charges=other_charges)
        return {key: float(value) for key, value in values.items()}

    def get_net_pnl(self, tradingsymbol=None, *, charges, exchange=None, mode=None,
                    prices=None, max_age_seconds=5, opening_positions=None):
        """Realized plus open gross P&L less explicit charges for the same scope."""
        with localcontext() as ctx:
            ctx.prec = 48
            fees = _total(charges)
        source = self.get_trading_mode() if mode is None else mode
        state = self._session
        scope = dict(exchange=exchange, mode=source)

        def snapshot():
            closed = self.get_realized_pnl(tradingsymbol, opening_positions=opening_positions, **scope)
            opened = self.get_unrealized_pnl(tradingsymbol, prices=prices, max_age_seconds=max_age_seconds, **scope)
            return closed, opened

        if isinstance(source, str) and source.upper() == "PAPER":
            # A partial fill must not move between the two P&L components mid-read.
            with self._mode_lock, self._stream.ticks.condition:
                closed, opened = snapshot()
        else:
            closed, opened = snapshot()
        if state is not self._session:
            raise ValidationError("Session changed during net P&L lookup.")
        with localcontext() as ctx:
            ctx.prec = 48
            return float(_money(Decimal(str(closed)) + Decimal(str(opened)) - fees))
