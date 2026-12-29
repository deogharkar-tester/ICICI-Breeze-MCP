"""Reconstruct current IST day's gross realized P&L from verified trade details."""
from collections.abc import Mapping
from datetime import datetime

from . import api
from .contracts import master_date
from .cost_basis import apply_fill, journal_fill
from .trading_calendar import IST
from .exceptions import InvalidResponseError, ValidationError
from .instrument_frame import _frame
from .portfolio import _contract, _live_positions
from .symbol_mapper import normalize
from .trades import _price, _window


def _opening(values):
    if not isinstance(values, Mapping):
        raise ValidationError("Supply opening positions by exact trading symbol.")
    result = {}
    for label, pair in values.items():
        symbol = normalize(label)
        if (symbol in result or not isinstance(pair, (tuple, list)) or len(pair) != 2
                or type(pair[0]) is not int or not 0 < abs(pair[0]) < 10**18):
            raise ValidationError("Use unique symbols with (signed units, average price).")
        try:
            result[symbol] = pair[0], _price(pair[1])
        except InvalidResponseError:
            raise ValidationError("Invalid opening cost.") from None
    return result


def _time(fill, day):
    try:
        date_part, clock = fill["exchange_trade_time"].strip().split()
        stamp = datetime.combine(master_date(date_part), datetime.strptime(clock, "%H:%M:%S").time())
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        raise InvalidResponseError("Invalid exchange execution time.") from None
    if stamp.date() != day:
        raise InvalidResponseError("Execution outside today's IST trade window.")
    return stamp


def _executions(client, state, segment, window, day, name):
    rows = client._read_trades(state, segment, **window)
    if not rows:
        return []
    frame = _frame(client._instrument_dir)
    events, orders, seen = [], set(), set()
    for row in rows:
        # Trade list product_type can describe the order type instead of the product.
        contract = dict(row)
        if segment == "NSE":
            contract["product_type"] = "CASH"
        elif str(row["product_type"]).upper() not in ("OPTIONS", "FUTURES"):
            side = str(row["right"]).upper()
            if side in ("CALL", "PUT", "CE", "PE"):
                contract["product_type"] = "OPTIONS"
            elif side in ("OTHERS", "NONE", "") and str(row["strike_price"]) in ("0", "0.0"):
                contract["product_type"] = "FUTURES"
        symbol = _contract(frame, contract, segment)
        if name and name != symbol:
            continue
        key = row["order_id"]
        if key in orders or row["action"] not in ("BUY", "SELL"):
            raise InvalidResponseError("Duplicate trade order or invalid action.")
        orders.add(key)
        fills = client._read_trades(state, segment, key)
        if sum(f["quantity"] for f in fills) != row["quantity"]:
            raise InvalidResponseError("Execution quantities differ from trade list.")
        for fill in fills:
            identity = fill["exchange_trade_id"] or fill["trade_id"]
            if (not identity or (symbol, str(identity)) in seen or fill["action"] != row["action"]
                    or normalize(fill["stock_code"]) != normalize(row["stock_code"])):
                raise InvalidResponseError("Duplicate or inconsistent trade detail.")
            seen.add((symbol, str(identity)))
            delta = fill["quantity"] * (1 if row["action"] == "BUY" else -1)
            events.append((_time(fill, day), (symbol, segment), delta, fill["execution_price"],
                           key, str(identity)))
    return events


def live_realized(client, state, segment, name, opening_positions, *, intraday=False, journal=None):
    opening = _opening({} if opening_positions is None else opening_positions)
    begin, end = _window(None, None)
    window = api.window(begin, end)
    costs, realized = {}, {}
    for ex in ([segment] if segment else ["NSE", "NFO"]):
        events = _executions(client, state, ex, window, begin.date(), name)
        previous = {}
        for stamp, key, delta, price, oid, eid in sorted(events, key=lambda item: item[0]):
            if key not in previous and key[0] in opening:
                costs[key] = opening[key[0]]
            if key in previous:
                last, units = previous[key]
                if last == stamp and units * delta < 0:
                    raise InvalidResponseError("Cannot sequence opposite fills in the same second.")
            previous[key] = stamp, delta
            if journal is None:
                apply_fill(costs, realized, key, delta, price)
            else:
                journal.append(journal_fill(costs, realized, key, delta, price,
                                            stamp.replace(tzinfo=IST), oid, eid))
        if previous and not intraday:
            current = _live_positions(client, state, ex)
            for key in previous:
                if costs.get(key, (0,))[0] != current.get(key, 0):
                    raise ValidationError("Trade quantities do not reconcile. Check opening_positions and recent fills.")
    if state is not client._session:
        raise ValidationError("Session changed during P&L lookup.")
    if intraday:
        current = _live_positions(client, state, None)
        if current != {key: pair[0] for key, pair in costs.items()}:
            raise ValidationError("Daily loss check requires reconciled intraday positions without carry.")
        return realized, costs
    return realized
