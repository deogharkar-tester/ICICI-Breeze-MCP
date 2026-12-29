"""Explicit, effective-dated fill assumptions for historical simulation."""
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal

from ..charges import _amount, _COMPONENTS, _decimal_charges
from ..exceptions import ValidationError


@dataclass(frozen=True)
class ChargeSchedule:
    effective_from: date | None = None
    brokerage: Decimal | None = None
    slippage: Decimal | None = None
    exchange_pct: Decimal = Decimal(0)
    sebi_pct: Decimal = Decimal(0)
    stt_buy_pct: Decimal = Decimal(0)
    stt_sell_pct: Decimal = Decimal(0)
    stamp_duty_pct: Decimal = Decimal(0)
    gst_pct: Decimal = Decimal(0)
    other_charges: Decimal = Decimal(0)


class CostSettings:
    def set_charge_schedule(self, *, effective_from=None, brokerage=None, slippage=None,
                            exchange_pct=0, sebi_pct=0, stt_buy_pct=0, stt_sell_pct=0,
                            stamp_duty_pct=0, gst_pct=0, other_charges=0):
        """Replace one complete schedule. Dates are inclusive IST execution dates."""
        if isinstance(effective_from, str):
            try:
                effective_from = date.fromisoformat(effective_from)
            except ValueError:
                raise ValidationError("Use an ISO effective_from date.") from None
        if effective_from is not None and type(effective_from) is not date:
            raise ValidationError("Use a date or YYYY-MM-DD for effective_from.")
        if slippage is not None:
            slippage = _amount(slippage, "slippage", percent=True)
            if slippage >= 100:
                raise ValidationError("Slippage must be below 100 percent.")
        rates = ChargeSchedule(
            effective_from=effective_from,
            brokerage=None if brokerage is None else _amount(brokerage, "brokerage"),
            slippage=slippage,
            exchange_pct=_amount(exchange_pct, "exchange_pct", percent=True),
            sebi_pct=_amount(sebi_pct, "sebi_pct", percent=True),
            stt_buy_pct=_amount(stt_buy_pct, "stt_buy_pct", percent=True),
            stt_sell_pct=_amount(stt_sell_pct, "stt_sell_pct", percent=True),
            stamp_duty_pct=_amount(stamp_duty_pct, "stamp_duty_pct", percent=True),
            gst_pct=_amount(gst_pct, "gst_pct", percent=True),
            other_charges=_amount(other_charges, "other_charges"))
        with self._lock:
            self._schedules[effective_from or date.min] = rates

    def get_charge_schedules(self):
        """Return independent copies ordered by effective date."""
        with self._lock:
            return [asdict(self._schedules[key]) for key in sorted(self._schedules)]

    def clear_charge_schedules(self):
        """Keep the configured flat brokerage and slippage only."""
        with self._lock:
            self._schedules.clear()


class FillCosts:
    def _reset_costs(self):
        self._fees = dict.fromkeys(_COMPONENTS, Decimal(0))
        self._total_charges = self._slippage_cost = Decimal(0)

    def _rates(self, day):
        for start, rates in self._schedules:
            if start <= day:
                return rates
        return ChargeSchedule()

    def _execution_price(self, order, reference, rates):
        pct = self._config.slippage if rates.slippage is None else rates.slippage
        buy = order["transaction_type"] == "BUY"
        price = reference * (1 + (pct if buy else -pct) / 100)
        limit = order["price"]
        if limit is not None:
            price = min(price, limit) if buy else max(price, limit)
        return price

    def _charges(self, side, quantity, price, rates):
        return _decimal_charges(
            transaction_type=side, quantity=quantity, price=price,
            brokerage=self._config.brokerage if rates.brokerage is None else rates.brokerage,
            exchange_pct=rates.exchange_pct, sebi_pct=rates.sebi_pct,
            stt_pct=rates.stt_buy_pct if side == "BUY" else rates.stt_sell_pct,
            stamp_duty_pct=rates.stamp_duty_pct, gst_pct=rates.gst_pct,
            other_charges=rates.other_charges, allow_zero_turnover=True)

    def _record_costs(self, order, reference, price, rates, fees):
        slip = abs(price - reference) * order["quantity"]
        self._slippage_cost += slip
        self._total_charges += fees["total_charges"]
        for key in self._fees:
            self._fees[key] += fees[key]
        order.update(reference_price=reference, slippage_cost=slip,
                     schedule_from=rates.effective_from, **fees)

    def get_cost_summary(self):
        """Gross realized P&L uses slipped execution prices. Net deducts charges once."""
        return dict(self._fees, total_charges=self._total_charges, slippage_cost=self._slippage_cost,
                    gross_pnl=self._realized, net_pnl=self._realized - self._total_charges)
