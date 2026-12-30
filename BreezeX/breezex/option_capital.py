"""PAPER funding estimates. No order placement, balance reads or assumed spread relief."""
from collections.abc import Mapping
from decimal import Decimal, ROUND_UP, localcontext

from .exceptions import ValidationError
from .option_selection import resolve_legs
from .orders import _price
from .pricing import _number

_PAISE = Decimal("0.01")
_ZERO = Decimal("0.00")


def _money(value, *, zero=False):
    amount = _number(value, zero=zero)
    if amount != amount.quantize(_PAISE):
        raise ValidationError("Use rupee amounts with at most two decimal places.")
    return amount.quantize(_PAISE)


def _margins(strategy, supplied, use_broker):
    if type(use_broker) is not bool:
        raise ValidationError("use_broker must be boolean.")
    if use_broker:
        if supplied is not None:
            raise ValidationError("Choose broker estimates or supplied margins, not both.")
        return {}
    expected = {leg.name for leg in strategy.legs if leg.direction == "SHORT"}
    if supplied is None:
        supplied = {}
    if not isinstance(supplied, Mapping) or set(supplied) != expected:
        raise ValidationError("Supply margin_per_lot keyed by every short leg name and no other legs.")
    return {name: _money(value) for name, value in supplied.items()}


def estimate(strategy, client, *, spot_price, premiums, deltas, margin_per_lot,
             use_broker, available_capital, buffer_percent):
    margins = _margins(strategy, margin_per_lot, use_broker)
    budget = None if available_capital is None else _money(available_capital, zero=True)
    percent = _number(buffer_percent, zero=True)
    rows = resolve_legs(strategy, client, spot_price, premiums, deltas, include_prices=True)
    # Validate the whole basket before the first optional account request.
    for row in rows.values():
        if row["instrument"] == "EQ":
            continue
        _price(row["premium"], row["tick_size"], "premium")

    with localcontext() as ctx:
        ctx.prec = 40
        paid = received = short_margin = _ZERO
        for name, row in rows.items():
            quantity = abs(row["units"])
            if row["instrument"] == "EQ":
                row.update(cost_basis=row["entry_price"] * quantity, capital_required=_ZERO)
                continue
            amount = (row["premium"] * quantity).quantize(_PAISE)
            margin = _ZERO
            if row["direction"] == "LONG":
                paid += amount
                required = amount
            else:
                received += amount
                if use_broker:
                    margin = _money(client.get_margin_required(
                        row["symbol"], exchange="NFO", transaction_type="SELL", quantity=quantity,
                        price=row["premium"], mode="LIVE"))
                else:
                    margin = margins[name] * row["lots"]
                short_margin += margin
                required = margin
            row.update(premium_amount=amount, short_margin=margin, capital_required=required)

        base = paid + short_margin
        buffer = (base * percent / 100).quantize(_PAISE, rounding=ROUND_UP)
        total = base + buffer
        return dict(name=strategy.name, currency="INR", legs=rows,
                    margin_source=("BROKER" if use_broker else "SUPPLIED") if received else "NONE",
                    premium_source="CACHED" if premiums is None else "SUPPLIED",
                    premium_paid=paid, premium_received=received, net_premium=received-paid,
                    short_margin=short_margin, base_capital=base, buffer_percent=percent,
                    buffer_amount=buffer, capital_required=total, available_capital=budget,
                    sufficient=None if budget is None else budget >= total,
                    shortfall=None if budget is None else max(_ZERO, total-budget),
                    remaining_capital=None if budget is None else budget-total)
