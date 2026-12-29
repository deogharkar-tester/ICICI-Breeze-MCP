"""NSE demat snapshots and indicative market values."""
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext

from . import api
from .exceptions import InvalidResponseError, ValidationError
from .symbol_mapper import normalize


def _quantity(value):
    try:
        units = Decimal(str(value))
        if units.is_finite() and 0 <= units < 10**18 and units == units.to_integral_value():
            return int(units)
    except InvalidOperation:
        pass
    raise InvalidResponseError("Invalid demat holding quantity.")


def _prices(prices):
    if not isinstance(prices, Mapping):
        raise ValidationError("Supply a mapping of trading symbols to prices.")
    result = {}
    for key, value in prices.items():
        name = normalize(key)
        if name in result:
            raise ValidationError("Duplicate price.")
        try:
            price = Decimal(str(value))
            if price.is_finite() and 0 < price < 10**18:
                result[name] = price
                continue
        except InvalidOperation:
            pass
        raise ValidationError("Prices must be finite and positive.")
    return result


def snapshot(client, mode, tradingsymbol):
    import pandas as pd
    if not isinstance(mode, str) or mode.upper() not in ("LIVE", "PAPER"):
        raise ValidationError("Use PAPER or LIVE.")
    mode = mode.upper()
    name = normalize(tradingsymbol) if tradingsymbol is not None else None
    rows = []
    if mode == "PAPER":
        positions = client.get_open_positions(mode="PAPER", exchange="NSE")
        for row in positions.itertuples():
            if row.net_quantity > 0 and (name is None or name == row.tradingsymbol):
                rows.append((row.tradingsymbol, row.net_quantity, mode))
    else:
        target = client.get_stock_code("NSE:" + name) if name else None
        data = client._call(api.holdings)["data"]
        if not isinstance(data, list):
            raise InvalidResponseError("Expected a demat holdings list.")
        seen = set()
        for row in data:
            if not isinstance(row, dict) or not isinstance(row.get("stock_code"), str) or not row["stock_code"].strip():
                raise InvalidResponseError("Missing demat stock code.")
            code = row["stock_code"].strip().upper()
            if target and code != target:
                continue
            units = _quantity(row.get("quantity"))
            if not units:
                continue
            symbol = client.get_trading_symbol(code)
            if symbol in seen or client.get_stock_code("NSE:" + symbol) != code:
                raise InvalidResponseError("Ambiguous demat holding. Inspect raw get_holdings().")
            seen.add(symbol)
            rows.append((symbol, units, mode))
    return pd.DataFrame.from_records(rows, columns=["tradingsymbol", "quantity", "trading_mode"])


def holding_value(client, tradingsymbol, mode, prices):
    supplied = _prices(prices) if prices is not None else None
    if supplied is None and isinstance(mode, str) and mode.upper() == "PAPER":
        raise ValidationError("Supply prices for PAPER holdings.")
    frame = snapshot(client, mode, tradingsymbol)
    if frame.empty:
        return 0.0
    if supplied is None:
        # Explicit NSE prefix bypasses strategy aliases that could redirect a quote.
        quotes = client.get_ltp_data(["NSE:" + name for name in frame.tradingsymbol])
        supplied = _prices({key.removeprefix("NSE:"): value for key, value in quotes.items()})
    with localcontext() as ctx:
        ctx.prec = 48
        total = Decimal(0)
        for row in frame.itertuples():
            if row.tradingsymbol not in supplied:
                raise ValidationError(f"Missing price for {row.tradingsymbol}.")
            total += supplied[row.tradingsymbol] * row.quantity
        return float(total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
