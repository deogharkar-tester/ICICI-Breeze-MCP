"""Explicit NFO identities independent of the current contract book."""
from datetime import date

from . import api, contracts, trading_calendar
from .exceptions import InvalidContractError, InvalidExpiryError, InvalidResponseError
from .symbol_mapper import normalize


def resolve(client, name, expiry, side, strike):
    match = contracts.PATTERN.fullmatch(normalize(name))
    if match:
        if any(value is not None for value in (expiry, side, strike)):
            raise InvalidContractError("Use a dated symbol alone or separate contract fields.")
        name, day, month, year, _, price, side = match.groups()
        if not year:
            raise InvalidExpiryError("Include the four-digit expiry year.")
        try:
            expiry = contracts.master_date(f"{day}-{month}-{year}")
        except ValueError:
            raise InvalidExpiryError("Invalid expired contract date.") from None
        strike = float(price) if price else None
    if isinstance(expiry, str):
        try:
            expiry = date.fromisoformat(expiry)
        except ValueError:
            raise InvalidExpiryError("Use an explicit YYYY-MM-DD expiry.") from None
    if type(expiry) is not date or expiry > trading_calendar._now().date():
        raise InvalidExpiryError("Supply a past NFO expiry date, not an expiry index.")
    args = client._contract(name, expiry=expiry, side=side, strike=strike)
    api.contract(**args)
    return args


def verify(rows, args):
    if not isinstance(rows, list):
        raise InvalidResponseError("Expected NFO history records.")
    for row in rows:
        try:
            matches = (row["exchange_code"] == "NFO" and row["stock_code"] == args["symbol"]
                       and row["product_type"].lower() == args["product"]
                       and contracts.master_date(row["expiry_date"]) == args["expiry"])
            if args["product"] == "options":
                matches = matches and contracts.matches_quote(row, args)
            else:
                matches = (matches and str(row.get("right") or "").upper() in ("", "*", "OTHERS", "XX")
                           and float(row.get("strike_price") or 0) == 0)
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            matches = False
        if not matches:
            raise InvalidResponseError("Unverified or mismatched expired NFO candle.")
