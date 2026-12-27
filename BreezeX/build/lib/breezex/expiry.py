"""Expiry selection from the published NFO snapshot, without weekday estimates."""
from datetime import date

from . import contracts
from .exceptions import InvalidContractError, InvalidExpiryError, InvalidSymbolError


def _option(product):
    key = str(product).strip().upper()
    if key in ("OPTION", "OPTIONS", "OPT"):
        return True
    if key in ("FUTURE", "FUTURES", "FUT"):
        return False
    raise InvalidContractError("Use OPTION or FUTURE.")


def _select(dates, index):
    if type(index) is not int or not 0 <= index < len(dates):
        raise InvalidExpiryError("No listed expiry at that zero-based index.")
    return dates[index]


def resolve_index(client, name, index, option):
    # Retain explicit slot configuration for existing raw requests.
    if type(index) is not int or index < 0:
        raise InvalidExpiryError("Supply a nonnegative integer expiry index.")
    if name in client.expiries:
        values = client.expiries[name]
        if not isinstance(values, (tuple, list)):
            raise InvalidExpiryError("Supply an ordered list of expiry dates.")
        value = _select(values, index)
        if type(value) is date or isinstance(value, str):
            return value
        raise InvalidExpiryError("Invalid configured expiry.")
    _, book = contracts._book(client, name, option)
    return _select(contracts.active_dates(book), index)


class ExpiryMixin:
    def get_expiry_date(self, Underlying, opt_fut="OPTION"):
        """All active listed dates in ISO order, including long-dated options."""
        _, book = contracts._book(self, Underlying, _option(opt_fut))
        return [d.isoformat() for d in contracts.active_dates(book)]

    def get_weekly_expiry(self, underlying, expiry=0):
        """Listed weekly-only NIFTY options, excluding monthly and longer cycles."""
        code, options = contracts._book(self, underlying, True)
        if code != "NIFTY":
            raise InvalidExpiryError("Weekly options are supported for NIFTY only.")
        try:
            _, futures = contracts._book(self, underlying, False)
        except InvalidSymbolError:
            raise InvalidExpiryError("Cannot identify monthly dates without futures.") from None
        months = {(d.year, d.month) for d in futures}
        weekly = [d for d in contracts.active_dates(options)
                  if (d.year, d.month) in months and d not in futures]
        return _select(weekly, expiry).isoformat()

    def get_monthly_expiry(self, underlying, expiry=0, opt_fut="OPTION"):
        """Monthly dates confirmed by a listed future for the same underlying."""
        _, futures = contracts._book(self, underlying, False)
        dates = contracts.active_dates(futures)
        if _option(opt_fut):
            _, options = contracts._book(self, underlying, True)
            dates = [d for d in dates if d in options]
        return _select(dates, expiry).isoformat()

    def get_days_to_expiry(self, underlying, expiry=0, opt_fut="OPTION"):
        """Calendar days in India, with zero on the selected expiry date."""
        _, book = contracts._book(self, underlying, _option(opt_fut))
        return (contracts._expiry(book, expiry) - contracts.today()).days
