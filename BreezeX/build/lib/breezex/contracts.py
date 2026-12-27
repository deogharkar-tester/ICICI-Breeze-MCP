"""Resolve listed NFO contracts using the current instrument snapshot."""
import csv
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
import re

from .exceptions import (InvalidContractError, InvalidExpiryError,
                         InvalidInstrumentMasterError, InvalidSymbolError)
from .instrument_cache import IST, status
from .trading_calendar import session_close
from .symbol_mapper import _signature, normalize

MONTHS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()
SIDES = {"CALL": "call", "CE": "call", "PUT": "put", "PE": "put"}
PATTERN = re.compile(
    r"(.+?)\s+(\d{1,2})\s+([A-Z]{3})(?:\s+(\d{4}))?\s+"
    r"(?:(FUT|FUTURE|FUTURES)|([0-9]+(?:\.[0-9]+)?)\s+(CE|PE|CALL|PUT))"
)


def today():
    return datetime.now(IST).date()


def master_date(text):
    day, month, year = text.strip().upper().split("-")
    return date(int(year), MONTHS.index(month) + 1, int(day))


def _strike(value):
    try:
        n = Decimal(str(value))
        if n.is_finite() and n > 0:
            return n
    except InvalidOperation:
        pass
    raise InvalidContractError("Supply a positive strike price.")


class _Book(dict):
    def __init__(self, index):
        super().__init__()
        self.index = index
        self.ticks = {}


def active_dates(book):
    """Roll automatic slots after the scheduled NFO close in India."""
    day = today()
    dates = sorted(d for d in book if d >= day)
    if dates and dates[0] == day:
        now = datetime.now(IST)
        if now.date() == day and now.time() >= session_close(day, "NFO", day if book.index else None):
            dates.pop(0)
    return dates


@lru_cache(maxsize=2)
def _load(root, generation):
    info = status(root)
    if not info["available"]:
        raise InvalidInstrumentMasterError("Refresh the NFO instrument master first.")
    path = Path(info["nfo"]["path"])
    listings, dates = {}, {}
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.reader(stream, strict=True)
            header = [s.strip().lower() for s in next(rows)]
            columns = [header.index(k) for k in ("shortname", "instrumentname", "expirydate",
                                                 "optiontype", "strikeprice", "lotsize", "ticksize")]
            for row in rows:
                code, kind, text, side, price, raw_lot, raw_tick = (row[i].strip().upper() for i in columns)
                if kind not in ("FUTIDX", "FUTSTK", "OPTIDX", "OPTSTK"):
                    continue
                if text not in dates:
                    dates[text] = master_date(text)
                option = kind.startswith("OPT")
                key = (SIDES[side], _strike(price)) if option else (None, None)
                if (code, option) not in listings:
                    listings[code, option] = _Book(kind.endswith("IDX"))
                book = listings[code, option]
                contracts = book.setdefault(dates[text], {})
                lot = int(raw_lot) if raw_lot.isdecimal() else 0
                # Conflicting duplicates must never yield a plausible quantity.
                contracts[key] = lot if contracts.get(key, lot) == lot else 0
                ticks = book.ticks.setdefault(dates[text], {})
                paise = int(raw_tick) if raw_tick.isdecimal() else 0
                ticks[key] = paise if ticks.get(key, paise) == paise else 0
    except (OSError, ValueError, KeyError, IndexError, StopIteration, csv.Error, OverflowError):
        raise InvalidInstrumentMasterError("Cannot parse the NFO contract master.") from None
    return path, _signature(path), listings


def _book(client, underlying, option):
    root = client._instrument_dir
    generation = _signature(root / "metadata.json")
    path, signature, listings = _load(root, generation)
    if _signature(path) != signature:
        _load.cache_clear()
        _, _, listings = _load(root, generation)
    code = client._code(underlying)
    book = listings.get((code, option))
    if not book:
        raise InvalidSymbolError("No listed NFO contracts for this underlying and product.")
    return code, book


def _expiry(book, value):
    if type(value) is int:
        dates = active_dates(book)
        if 0 <= value < len(dates):
            return dates[value]
    if isinstance(value, str):
        try:
            value = date.fromisoformat(value)
        except ValueError:
            raise InvalidExpiryError("Use a listed YYYY-MM-DD expiry.") from None
    if type(value) is date and value in book and value >= today():
        return value
    raise InvalidExpiryError("Use an unexpired listed date or a valid zero-based expiry index.")


def _validate(book, expiry, side, strike):
    if (side, strike) not in book[expiry]:
        raise InvalidContractError("No contract for this strike, side and expiry.")


def generate(client, underlying, expiry, strike=None, option_type=None):
    name = normalize(underlying)
    side = price = None
    if option_type is not None:
        side = SIDES.get(str(option_type).strip().upper())
        if not side:
            raise InvalidContractError("Use CE, CALL, PE or PUT.")
        price = _strike(strike)
    _, book = _book(client, name, side is not None)
    day = _expiry(book, expiry)
    _validate(book, day, side, price)
    suffix = "FUT" if not side else f"{format(price.normalize(), 'f')} {side.upper()}"
    return f"{name} {day.day:02d} {MONTHS[day.month-1]} {day.year} {suffix}"


def _listed_symbol(client, name):
    match = PATTERN.fullmatch(normalize(name))
    if not match:
        return None
    underlying, day, month, year, future, price, right = match.groups()
    code, book = _book(client, underlying, not future)
    cutoff = today()
    choices = [d for d in book if d >= cutoff and d.day == int(day)
               and MONTHS[d.month-1] == month and (not year or d.year == int(year))]
    if len(choices) != 1:
        raise InvalidExpiryError("Use a unique listed expiry including the year.")
    side = SIDES.get(right)
    strike = _strike(price) if price else None
    _validate(book, choices[0], side, strike)
    return code, book, choices[0], side, strike


def parse(client, name):
    listed = _listed_symbol(client, name)
    if listed is None:
        return None
    code, _, expiry, side, strike = listed
    return dict(symbol=code, product="options" if side else "futures", expiry=expiry,
                side=side, strike=float(strike) if strike is not None else None)


def lot_size(client, name, expiry, option):
    listed = _listed_symbol(client, name)
    if listed is not None:
        if expiry is not None:
            raise InvalidContractError("The supplied symbol already specifies its expiry.")
        _, book, day, side, strike = listed
        if option is not None and option != (side is not None):
            raise InvalidContractError("Product does not match the supplied symbol.")
        lot = book[day][side, strike]
    else:
        _, book = _book(client, name, True if option is None else option)
        day = _expiry(book, 0 if expiry is None else expiry)
        sizes = set(book[day].values())
        if len(sizes) != 1:
            raise InvalidContractError("Lot sizes differ for this expiry. Supply the exact contract symbol.")
        lot = sizes.pop()
    if lot <= 0:
        raise InvalidInstrumentMasterError("Missing, invalid or conflicting NFO lot size. Refresh instruments.")
    return lot


def matches_quote(row, args):
    """Reject same-underlying quotes for other expiries, strikes or rights."""
    if args["product"] == "cash":
        return True
    try:
        if master_date(row["expiry_date"]) != args["expiry"]:
            return False
        right = str(row["right"]).upper()
        if args["product"] == "futures":
            return right in ("*", "OTHERS", "XX") and float(row["strike_price"]) == 0
        side = {"C": "call", "P": "put"}.get(right, SIDES.get(right))
        return side == args["side"] and float(row["strike_price"]) == args["strike"]
    except (AttributeError, TypeError, ValueError, KeyError, OverflowError):
        return False
