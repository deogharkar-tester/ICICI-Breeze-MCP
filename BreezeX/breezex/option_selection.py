"""Resolve option plans against one local instrument snapshot without placing orders."""
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from . import trading_calendar as calendar
from .exceptions import InvalidExpiryError, MarketDataUnavailableError, ValidationError
from .instrument_frame import _frame
from .pricing import _number


PERIODS = frozenset(("CURRENT_WEEK", "NEXT_WEEK", "CURRENT_MONTH", "NEXT_MONTH"))


def active_expiries(rows, now, index):
    return sorted(day for day in set(rows.expiry.dt.date) if day > now.date() or
                  (day == now.date() and now.time() < calendar.session_close(
                      day, "NFO", day if index else None)))


def select_strike(prices, side, selector, steps, spot):
    ladder = sorted({Decimal(str(k)) for k in prices})
    if not ladder:
        raise ValidationError("No strikes available for this option side.")
    atm = min(range(len(ladder)), key=lambda i: abs(ladder[i] - spot))
    direction = 1 if (side == "CE") == (selector == "OTM") else -1
    position = atm if selector == "ATM" else atm + direction * steps
    if not 0 <= position < len(ladder):
        raise ValidationError("Insufficient listed strikes for this selection.")
    return ladder[position]


def _select_date(selector, dates, monthly, today):
    if type(selector) is int:
        if selector < len(dates):
            return dates[selector]
    elif selector in ("CURRENT_WEEK", "NEXT_WEEK"):
        monday = today - timedelta(days=today.weekday())
        if selector == "NEXT_WEEK":
            monday += timedelta(days=7)
        for day in dates:
            if monday <= day < monday + timedelta(days=7):
                return day
    elif selector in ("CURRENT_MONTH", "NEXT_MONTH"):
        month = today.year * 12 + today.month + int(selector == "NEXT_MONTH")
        for day in dates:
            if day.year * 12 + day.month == month and day in monthly:
                return day
    else:
        day = date.fromisoformat(selector)
        if day in dates:
            return day
    raise InvalidExpiryError(f"No active listed expiry for {selector}.")


def _snapshot(strategy, client):
    if client.get_trading_mode() != "PAPER" or not client.get_instrument_status()["fresh"]:
        raise ValidationError("Use PAPER mode and a fresh instrument master.")
    frame = _frame(client._instrument_dir)
    index = strategy.config.exchange == "INDEX"
    suffix = "IDX" if index else "STK"
    rows = frame[(frame.exchange == "NFO") & (frame.stock_code == client._code(strategy.symbol))]
    options = rows[rows.instrument_name == "OPT" + suffix]
    if options.empty:
        raise ValidationError("No listed options for this underlying and exchange.")
    monthly = set(rows.loc[rows.instrument_name == "FUT" + suffix, "expiry"].dt.date)
    now = calendar._now()
    return options, active_expiries(options, now, index), monthly, now.date()


def resolve_expiry(strategy, client, selector):
    _, dates, monthly, today = _snapshot(strategy, client)
    return _select_date(selector, dates, monthly, today).isoformat()


def _spot(strategy, client, supplied, required):
    if supplied is not None:
        return _number(supplied)
    if not required and not any(leg.strike in ("ATM", "ITM", "OTM") for leg in strategy.legs):
        return None
    limit = strategy.config.max_age_seconds
    tick = client.get_cached_tick(strategy.symbol, max_age_seconds=limit)
    stamp = tick.get("last_trade_time") if tick else None
    if (not isinstance(stamp, datetime) or stamp.utcoffset() is None or
            not 0 <= (calendar._now() - stamp).total_seconds() <= limit):
        raise ValidationError("Supply spot_price or a fresh underlying tick.")
    return _number(tick.get("ltp"))


def _listings(strategy, client):
    if not strategy.legs:
        raise ValidationError("Add at least one option leg before resolving contracts.")
    options, dates, monthly, today = _snapshot(strategy, client)
    days = options.expiry.dt.date
    for leg in strategy.legs:
        day = _select_date(leg.expiry, dates, monthly, today)
        rows = options[(days == day) & (options.option_type == leg.instrument)]
        yield leg, day, rows


def premium_candidates(strategy, client):
    return {leg.name: rows.sort_values("strike_price").trading_symbol.tolist()
            for leg, _, rows in _listings(strategy, client) if leg.premium is not None}


def delta_candidates(strategy, client):
    return {leg.name: rows.sort_values("strike_price").trading_symbol.tolist()
            for leg, _, rows in _listings(strategy, client) if leg.delta is not None}


def _premium_prices(strategy, client, listings, supplied, infer_delta, include_prices):
    names = {name for leg, _, rows in listings
             if include_prices or leg.premium is not None or (infer_delta and leg.delta is not None)
             for name in rows.trading_symbol}
    if supplied is not None:
        if not isinstance(supplied, Mapping) or not names:
            raise ValidationError("Supply a symbol-to-price mapping for legs requiring prices.")
        return {name: _number(supplied[name]) for name in names if name in supplied}
    if not names:
        return {}
    limit = strategy.config.max_age_seconds
    ticks = client._stream.ticks.cached(sorted(names), limit)
    now = calendar._now()
    prices = {}
    for name, tick in ticks.items():
        stamp = tick.get("last_trade_time") if tick else None
        if (isinstance(stamp, datetime) and stamp.utcoffset() is not None
                and 0 <= (now - stamp).total_seconds() <= limit):
            try:
                prices[name] = _number(tick.get("ltp"))
            except ValidationError:
                continue
    return prices


def _premium_strike(leg, rows, prices):
    candidates = []
    for row in rows.itertuples():
        value = prices.get(row.trading_symbol)
        if value is None:
            continue
        gap = value - leg.premium
        if ((leg.premium_rule == "AT_MOST" and gap > 0) or
                (leg.premium_rule == "AT_LEAST" and gap < 0) or
                (leg.tolerance is not None and abs(gap) > leg.tolerance)):
            continue
        candidates.append((abs(gap), Decimal(str(row.strike_price)), value))
    if not candidates:
        raise ValidationError(f"No eligible option premium for leg {leg.name}.")
    gap, strike, value = min(candidates)
    return strike, dict(premium=value, target_premium=leg.premium, premium_difference=gap,
                        premium_rule=leg.premium_rule, eligible_count=len(candidates))


def signed_delta(value, instrument, *, target=False):
    try:
        delta = Decimal(str(value))
    except InvalidOperation:
        raise ValidationError("Supply a numeric Delta.") from None
    put = instrument.strip().upper() in ("PE", "PUT")
    if not delta.is_finite() or abs(delta) > 1:
        raise ValidationError("Delta must be finite and within [-1, 1].")
    if target:
        if not 0 < abs(delta) < 1 or (not put and delta < 0):
            raise ValidationError("Use a Delta magnitude strictly between 0 and 1 or a signed put target.")
        return -abs(delta) if put else delta
    if (put and delta > 0) or (not put and delta < 0):
        raise ValidationError("Use nonpositive put and nonnegative call Deltas.")
    return delta


def _delta_strike(leg, rows, values):
    candidates = []
    for row in rows.itertuples():
        raw = values.get(row.trading_symbol)
        if raw is None:
            continue
        delta = signed_delta(raw, leg.instrument)
        gap = abs(delta - leg.delta)
        if leg.tolerance is None or gap <= leg.tolerance:
            candidates.append((gap, Decimal(str(row.strike_price)), delta))
    if not candidates:
        raise ValidationError(f"No eligible Delta for leg {leg.name}.")
    gap, strike, delta = min(candidates)
    return strike, dict(delta=delta, target_delta=leg.delta, delta_difference=gap,
                        eligible_count=len(candidates))


def _calculate_deltas(client, config, listings, spot, prices, iv, as_of):
    values = {}
    as_of = calendar._local(as_of)
    for leg, day, rows in listings:
        if leg.delta is None:
            continue
        for row in rows.itertuples():
            symbol = row.trading_symbol
            sigma = iv.get(symbol) if isinstance(iv, Mapping) else iv
            if symbol in values or (sigma is None and (iv is not None or symbol not in prices)):
                continue
            inputs = {"iv": sigma} if sigma is not None else {"option_price": float(prices[symbol])}
            try:
                result = client.calculate_greeks(
                    float(spot), row.strike_price, leg.instrument, day,
                    **inputs,
                    risk_free_rate=config.risk_free_rate, dividend_yield=config.dividend_yield,
                    as_of=as_of, is_index=config.exchange == "INDEX")
                values[symbol] = result["delta"]
            except MarketDataUnavailableError:
                # No implied volatility solution for this price.
                values[symbol] = None
    return values


def resolve_legs(strategy, client, spot_price, premiums=None, deltas=None, *, include_prices=False, iv=None, as_of=None):
    listings = list(_listings(strategy, client))
    if strategy.strategy_type in ("CALENDAR", "DIAGONAL") and listings[0][1] >= listings[1][1]:
        raise ValidationError("The far expiry must follow the near expiry.")
    has_delta = any(leg.delta is not None for leg in strategy.legs)
    if deltas is not None and (not isinstance(deltas, Mapping) or not has_delta):
        raise ValidationError("Supply a symbol-to-Delta mapping for Delta legs.")
    infer_delta = has_delta and deltas is None
    if infer_delta and strategy.config.risk_free_rate is None:
        raise ValidationError("Supply deltas or configure risk_free_rate to calculate Delta.")
    spot = _spot(strategy, client, spot_price, infer_delta)
    prices = _premium_prices(strategy, client, listings, premiums, infer_delta and iv is None, include_prices)
    if infer_delta:
        deltas = _calculate_deltas(client, strategy.config, listings, spot, prices, iv, as_of)
    shared = None
    if strategy.strategy_type in ("STRADDLE", "IRON_BUTTERFLY", "CALENDAR", "SYNTHETIC_FUTURES"):
        ladders = [set(rows.strike_price) for leg, _, rows in listings if leg.strike == "ATM"]
        if ladders:
            common = set.intersection(*ladders)
            if not common:
                raise ValidationError("No listed strike shared by both ATM legs.")
            shared = select_strike(common, "CE", "ATM", 1, spot)
    result, seen = {}, set()
    # Resolve reference contracts before their dependent wings.
    for leg, day, rows in sorted(listings, key=lambda item: item[0].strike == "WING"):
        strike = shared if leg.strike == "ATM" and shared is not None else leg.strike
        details = {}
        if strike == "WING":
            call = leg.instrument == "CE"
            reference = "long" if leg.direction == "SHORT" else "short"
            inner = result[reference + ("_call" if call else "_put")]["strike"]
            if leg.hedge_distance is not None:
                strike = inner + leg.hedge_distance if call else inner - leg.hedge_distance
            else:
                strike = select_strike(rows.strike_price, leg.instrument, "OTM", leg.steps, inner)
        elif leg.delta is not None:
            if strategy.strategy_type == "IRON_CONDOR" and spot is not None:
                rows = rows[rows.strike_price > float(spot) if leg.instrument == "CE"
                            else rows.strike_price < float(spot)]
            strike, details = _delta_strike(leg, rows, deltas)
            details["delta_source"] = "CALCULATED" if infer_delta else "SUPPLIED"
        elif leg.premium is not None:
            strike, details = _premium_strike(leg, rows, prices)
        elif isinstance(strike, str):
            strike = select_strike(rows.strike_price, leg.instrument, strike, leg.steps, spot)
        matches = rows[rows.strike_price == float(strike)]
        if len(matches) != 1 or Decimal(str(matches.iloc[0].strike_price)) != strike:
            raise ValidationError(f"{leg.name} requires exactly one listed strike.")
        row = matches.iloc[0]
        if row.trading_symbol in seen:
            raise ValidationError("Multiple legs resolve to the same contract.")
        if include_prices:
            if row.trading_symbol not in prices:
                raise ValidationError(f"Missing or stale premium for {leg.name} ({row.trading_symbol}).")
            details["premium"] = prices[row.trading_symbol]
        seen.add(row.trading_symbol)
        lot = int(row.lot_size)
        result[leg.name] = dict(symbol=row.trading_symbol, expiry=day.isoformat(), strike=strike,
                                instrument=leg.instrument, direction=leg.direction, lots=leg.lots,
                                lot_size=lot, units=lot * leg.lots * (1 if leg.direction == "LONG" else -1),
                                tick_size=Decimal(str(row.tick_size)), spot_price=spot, **details)
    if any(leg.strike == "WING" for leg in strategy.legs):
        result = {leg.name: result[leg.name] for leg in strategy.legs}
    if strategy.strategy_type in ("IRON_CONDOR", "IRON_BUTTERFLY"):
        low, put, call, high = (row["strike"] for row in result.values())
        if strategy.strategy_type == "IRON_BUTTERFLY":
            if not low < put == call < high:
                raise ValidationError("Iron butterfly wings must surround the shared strike.")
        elif not low < put < call < high:
            raise ValidationError("Iron condor strikes must increase from long put through long call.")
        elif strategy.legs[0].strike == "WING" and spot is not None and not put < spot < call:
            raise ValidationError("The short strikes must surround the underlying price.")
    if strategy.strategy_type != "CUSTOM" and len({row["lot_size"] for row in result.values()}) != 1:
        raise ValidationError("Paired contracts must have matching lot sizes.")
    if strategy.strategy_type == "STRANGLE" and strategy.legs[0].strike == "OTM":
        strikes = {row["instrument"]: row["strike"] for row in result.values()}
        if not strikes["PE"] < spot < strikes["CE"]:
            raise ValidationError("The selected strangle strikes must surround the underlying price.")
    if strategy.stock_entry is not None:
        units = abs(next(iter(result.values()))["units"])
        if strategy.shares is not None and strategy.shares != units:
            raise ValidationError(f"Allocate exactly {units} shares for these option lots.")
        stock = dict(symbol=strategy.symbol, instrument="EQ", direction="LONG", units=units,
                     entry_price=strategy.stock_entry, spot_price=spot)
        return {"stock": stock, **result}
    return result
