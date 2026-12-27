"""Normalize a verified Breeze snapshot without inferring missing market data."""
from datetime import datetime, time
from decimal import Decimal
from math import isfinite

from . import trading_calendar as calendar
from .contracts import master_date
from .exceptions import CalendarUnavailableError, StaleQuoteError, ValidationError
from .symbol_mapper import tables


def validate(max_age_seconds, require_fresh):
    if (type(max_age_seconds) not in (int, float) or max_age_seconds < 0 or
            (type(max_age_seconds) is float and not isfinite(max_age_seconds))):
        raise ValidationError("Use a finite nonnegative age in seconds.")
    if type(require_fresh) is not bool:
        raise ValidationError("require_fresh must be boolean.")


def _number(value, *, quantity=False):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not isfinite(number) or number < 0:
        return None
    if quantity:
        return int(number) if number.is_integer() else None
    return number or None


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        text = value.strip()
        if text[2:3] == "-":
            day, clock = text.split()
            stamp = datetime.combine(master_date(day), time.fromisoformat(clock))
        else:
            if text[10:11] not in ("T", " "):
                return None
            stamp = datetime.fromisoformat(text)
        if stamp.tzinfo is None:
            return stamp.replace(tzinfo=calendar.IST)
        return stamp.astimezone(calendar.IST)
    except (ValueError, OverflowError):
        return None


def _market_open(folder, args, now):
    expiry = args["expiry"]
    if expiry is None:
        return calendar.is_market_open(now)
    if expiry < now.date():
        return False
    indices = tables(folder)[2]
    code = args["symbol"]
    is_index = code == "NIFTY" or any(code in codes for codes in indices.values())
    return calendar.is_market_open(now, "NFO", index_expiry=expiry if is_index else None)


def normalize(folder, name, args, row, ltp, now, limit, strict):
    raw = row.get("ltt")
    stamp = _timestamp(raw)
    age = (now - stamp).total_seconds() if stamp else None
    try:
        opened = _market_open(folder, args, now)
    except CalendarUnavailableError:
        opened = None
    if stamp is None:
        reason = "missing_timestamp" if raw in (None, "", "NA") else "invalid_timestamp"
    elif age < 0:
        reason = "future_timestamp"
    elif opened is None:
        reason = "calendar_unavailable"
    elif not opened:
        reason = "market_closed"
    elif stamp.date() != now.date() or stamp.time() < calendar.session_open(now.date()):
        reason = "outside_session"
    else:
        reason = "fresh" if age <= limit else "stale"
    if strict and reason != "fresh":
        raise StaleQuoteError(f'Cannot verify fresh trade for {args["symbol"]} ({reason}).')

    previous = _number(row.get("previous_close"))
    change = Decimal(str(ltp)) - Decimal(str(previous)) if previous else None
    return dict(
        trading_symbol=name, stock_code=args["symbol"], exchange=row["exchange_code"],
        product=args["product"], expiry=args["expiry"], side=args["side"], strike=args["strike"],
        ltp=ltp, last_trade_time=stamp, checked_at=now, age_seconds=age,
        market_open=opened, freshness=reason, is_fresh=reason == "fresh",
        is_stale=age is not None and age > limit,
        open=_number(row.get("open")), high=_number(row.get("high")),
        low=_number(row.get("low")), previous_close=previous,
        change=float(change) if previous else None,
        change_pct=float(change * 100 / Decimal(str(previous))) if previous else None,
        volume=_number(row.get("total_quantity_traded"), quantity=True),
        open_interest=_number(row.get("open_interest"), quantity=True),
        **top_of_book(row),
    )


def top_of_book(row):
    bid = _number(row.get("best_bid_price"))
    ask = _number(row.get("best_offer_price"))
    return dict(
        bid=bid, ask=ask, bid_quantity=_number(row.get("best_bid_quantity"), quantity=True),
        ask_quantity=_number(row.get("best_offer_quantity"), quantity=True),
        spread=float(Decimal(str(ask)) - Decimal(str(bid))) if bid and ask and ask >= bid else None,
    )


def book_status(book):
    bid, ask = book["bid"], book["ask"]
    if bid is None and ask is None:
        return "unavailable"
    elif bid is None:
        return "ask_only"
    elif ask is None:
        return "bid_only"
    elif bid > ask:
        return "crossed"
    elif None in (book["bid_quantity"], book["ask_quantity"]):
        return "partial"
    else:
        return "available"

