"""Expiry-specific listed strikes and price increments in rupees."""
from collections import Counter
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, ROUND_FLOOR, ROUND_CEILING
from itertools import pairwise

from . import contracts
from .exceptions import (InvalidContractError, InvalidInstrumentMasterError,
                         InvalidSymbolError, MarketDataUnavailableError, ValidationError)
from .expiry import _option
from .symbol_mapper import tables


def _number(value, *, zero=False):
    try:
        n = Decimal(str(value))
        if n.is_finite() and (n > 0 or (zero and n == 0)) and -12 <= n.adjusted() <= 12:
            return n
    except InvalidOperation:
        pass
    raise ValidationError("Supply a finite positive price or increment within the supported range.")


def _strikes(client, underlying, expiry, option_type):
    side = None
    if option_type is not None:
        side = contracts.SIDES.get(str(option_type).strip().upper())
        if not side:
            raise InvalidContractError("Use CE, PE, CALL or PUT.")
    _, book = contracts._book(client, underlying, True)
    day = contracts._expiry(book, expiry)
    values = sorted({k for right, k in book[day] if side is None or side == right})
    if not values:
        raise MarketDataUnavailableError("No listed strikes for this expiry and side.")
    return values


def _tick(paise):
    if not paise:
        raise InvalidInstrumentMasterError("Missing, invalid or conflicting NFO tick size.")
    return paise / 100


def _common(ticks):
    values = set(ticks.values())
    if len(values) != 1:
        raise InvalidContractError("Tick sizes differ. Supply an exact derivative symbol.")
    return _tick(values.pop())


class PricingMixin:
    def get_available_strikes(self, underlying, expiry=0, option_type=None):
        """Sorted distinct strikes. By default include both calls and puts."""
        return [float(k) for k in _strikes(self, underlying, expiry, option_type)]

    def get_strike_interval(self, underlying, expiry=0, option_type=None):
        """Most frequent adjacent gap, choosing the smaller gap on a tie."""
        counts = Counter(b - a for a, b in pairwise(_strikes(self, underlying, expiry, option_type)))
        if not counts:
            raise MarketDataUnavailableError("Two distinct strikes are required for an interval.")
        return float(min(counts, key=lambda gap: (-counts[gap], gap)))

    def get_nearest_strike(self, underlying, spot_price, expiry=0, option_type=None):
        """Find a listed strike, preferring the lower one on an exact tie."""
        spot = _number(spot_price)
        return float(min(_strikes(self, underlying, expiry, option_type), key=lambda k: abs(k - spot)))

    def get_tick_size(self, tradingsymbol, expiry=None, opt_fut=None, *, allow_unverified=False):
        """Rupees per tick. Bare equities use the corresponding stock futures tick."""
        listed = contracts._listed_symbol(self, tradingsymbol)
        if listed is not None:
            _, book, day, side, strike = listed
            if expiry is not None or (opt_fut is not None and _option(opt_fut) != (side is not None)):
                raise InvalidContractError("Supply the derivative symbol without conflicting fields.")
            return _tick(book.ticks[day][side, strike])
        if expiry is not None or opt_fut is not None:
            _, book = contracts._book(self, tradingsymbol, True if opt_fut is None else _option(opt_fut))
            day = contracts._expiry(book, 0 if expiry is None else expiry)
            return _common(book.ticks[day])

        code = self.get_stock_code(tradingsymbol)
        cash = tables(self._instrument_dir)[3].get(code)
        if cash is None:
            raise InvalidContractError("For an index specify opt_fut='OPTION' or 'FUTURE'.")
        series, raw = cash
        if series == "EQ":
            try:
                _, book = contracts._book(self, "BREEZE:" + code, False)
            except InvalidSymbolError:
                pass
            else:
                if not book.index:
                    return _common(book.ticks[contracts._expiry(book, 0)])
        if allow_unverified is not True:
            raise MarketDataUnavailableError("Unverified cash tick. No matching stock future.")
        try:
            return float(_number(raw))
        except ValidationError:
            raise InvalidInstrumentMasterError("Invalid cash tick size.") from None

    @staticmethod
    def round_to_tick_size(price, tick_size, mode="nearest"):
        """Round a nonnegative price to a multiple of a tick in rupees."""
        rules = {"nearest": ROUND_HALF_UP, "down": ROUND_FLOOR, "up": ROUND_CEILING}
        rule = rules.get(str(mode).lower())
        if rule is None:
            raise ValidationError("Use nearest, down or up.")
        price, tick = _number(price, zero=True), _number(tick_size)
        units = (price / tick).to_integral_value(rounding=rule)
        return float(units * tick)
