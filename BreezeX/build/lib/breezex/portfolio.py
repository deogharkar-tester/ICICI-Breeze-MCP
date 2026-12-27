"""Read-only account and order book access."""
from . import api
from .exceptions import InvalidContractError, InvalidDateRangeError, InvalidResponseError


def _exchange(value):
    if not isinstance(value, str) or value.upper() not in ("NSE", "NFO"):
        raise InvalidContractError("Use NSE or NFO.")
    return value.upper()


def _table(data):
    import pandas as pd
    try:
        return pd.DataFrame(data)
    except (TypeError, ValueError, KeyError, OverflowError):
        raise InvalidResponseError("Malformed account records.") from None


class PortfolioMixin:
    def get_positions(self):
        return _table(self._call(api.positions)["data"])

    def get_holdings(self):
        return _table(self._call(api.holdings)["data"])

    def get_funds(self):
        return self._call(api.funds)["data"]

    def get_margins(self, exchange="NFO"):
        return self._call(api.margins, _exchange(exchange))["data"]

    def get_orderbook(self, exchange="NSE", start=None, end=None):
        import pandas as pd
        try:
            end = pd.Timestamp.now(tz="Asia/Kolkata") if end is None else pd.Timestamp(end)
            start = end.normalize() if start is None else pd.Timestamp(start)
            if pd.isna(start) or pd.isna(end):
                raise ValueError
        except (TypeError, ValueError, AttributeError, OverflowError):
            raise InvalidDateRangeError("Use order timestamps with timezone offsets.") from None
        return _table(self._call(api.orders, _exchange(exchange), start, end)["data"])
