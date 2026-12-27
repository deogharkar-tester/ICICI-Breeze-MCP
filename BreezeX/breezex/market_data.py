"""Quote snapshots and last traded prices."""
from math import isfinite
from time import sleep

from . import api, contracts, quotes, trading_calendar
from .exceptions import (InvalidResponseError, InvalidSymbolError, MarketDataUnavailableError,
                         ValidationError)


def _price(row):
    value = row.get("ltp")
    if value is None or value in ("", "NA"):
        raise MarketDataUnavailableError("No last traded price available.")
    try:
        price = float(value)
    except (TypeError, ValueError, OverflowError):
        raise InvalidResponseError("Invalid last traded price.") from None
    if isinstance(value, bool) or not isfinite(price) or price < 0:
        raise InvalidResponseError("Invalid last traded price.")
    if price == 0:
        raise MarketDataUnavailableError("No positive last traded price available.")
    return price


class MarketDataMixin:
    def get_quote(self, tradingsymbol, **contract):
        return self._quote_for(self._contract(tradingsymbol, **contract))

    def _quote_for(self, args):
        rows = self._call(api.quote, **args)["data"]
        if not isinstance(rows, list):
            raise InvalidResponseError("Expected a list of quotes.")
        exchange = "NSE" if args["product"] == "cash" else "NFO"
        for row in rows:
            if not isinstance(row, dict) or "exchange_code" not in row:
                raise InvalidResponseError("Malformed quote record.")
            if row["exchange_code"] == exchange:
                if "stock_code" not in row:
                    raise InvalidResponseError("Quote has no symbol.")
                if row["stock_code"] == args["symbol"] and contracts.matches_quote(row, args):
                    return row
        raise MarketDataUnavailableError("No matching Breeze quote.")

    def get_market_depth(self, tradingsymbol, *, levels=1, **contract):
        """Return one REST snapshot. Rows beyond the best prices are unsupported."""
        import pandas as pd

        if type(levels) is not int or not 1 <= levels <= 5:
            raise ValidationError("Use an integer from 1 to 5 for levels.")
        args = self._contract(tradingsymbol, **contract)
        row = self._quote_for(args)
        checked_at = trading_calendar._now()
        book = quotes.top_of_book(row)
        bid, ask = book["bid"], book["ask"]
        if bid is None and ask is None:
            status = "unavailable"
        elif bid is None:
            status = "ask_only"
        elif ask is None:
            status = "bid_only"
        elif bid > ask:
            status = "crossed"
        elif None in (book["bid_quantity"], book["ask_quantity"]):
            status = "partial"
        else:
            status = "available"

        records = [dict(level=1, status=status, **book)]
        records.extend(dict(level=i, status="unsupported") for i in range(2, levels + 1))
        frame = pd.DataFrame(records).astype({
            "bid": "Float64", "ask": "Float64", "spread": "Float64",
            "bid_quantity": "Int64", "ask_quantity": "Int64",
        })
        frame.insert(0, "trading_symbol", tradingsymbol)
        frame["exchange"] = row["exchange_code"]
        frame["checked_at"] = checked_at
        return frame

    def get_ltp_data(self, names, *, interval=2.0, **contract):
        """Return positive prices keyed by input name. Fail on any missing price."""
        return self._batch(names, interval, False, contract)

    def get_ltp_report(self, names, *, interval=2.0, **contract):
        """Include per-symbol broker timestamps and sanitized symbol errors."""
        return self._batch(names, interval, True, contract)

    def get_advanced_quote(self, tradingsymbol, *, max_age_seconds=60, require_fresh=False,
                           **contract):
        """Return a normalized quote with session and trade-age diagnostics."""
        return self._batch([tradingsymbol], 0, False, contract,
                           (max_age_seconds, require_fresh))[0]

    def get_quotes_df(self, names, *, interval=2.0, max_age_seconds=60, require_fresh=False,
                      **contract):
        """Evaluate every trade at batch completion using one IST timestamp."""
        import pandas as pd
        return pd.DataFrame(self._batch(names, interval, False, contract,
                                       (max_age_seconds, require_fresh)))

    def _batch(self, names, interval, report, contract, freshness=None):
        if freshness:
            quotes.validate(*freshness)
        if type(interval) not in (int, float) or not 0 <= interval <= 300:
            raise ValidationError("Use an interval between 0 and 300 seconds.")
        if isinstance(names, str):
            names = [names]
        try:
            names = dict.fromkeys(names)
        except TypeError:
            raise InvalidSymbolError("Provide a symbol or iterable of symbols.") from None

        # Freeze expiry slots and validate all local arguments before fetching.
        plan, keys, results = {}, {}, {}
        for name in names:
            try:
                args = self._contract(name, **contract)
                fields = api.contract(**args)
            except ValidationError as exc:
                if not report or not isinstance(name, str):
                    raise
                results[name] = {"ltp": None, "ltt": None, "status": exc.status}
                continue
            key = tuple(fields.items())
            keys[name] = key
            plan.setdefault(key, args)

        snapshots = {}
        for index, (key, args) in enumerate(plan.items()):
            if index and interval:
                sleep(interval)
            try:
                row = self._quote_for(args)
                if freshness:
                    snapshots[key] = (row, _price(row))
                    continue
                snapshots[key] = {"ltp": _price(row), "ltt": row.get("ltt"), "status": "ok"}
            except (ValidationError, MarketDataUnavailableError, InvalidResponseError) as exc:
                if not report:
                    raise
                snapshots[key] = {"ltp": None, "ltt": None, "status": exc.status}
        if freshness:
            now = trading_calendar._now()
            return [quotes.normalize(self._instrument_dir, name, plan[key], *snapshots[key],
                                     now, *freshness) for name, key in keys.items()]
        if not report:
            return {name: snapshots[key]["ltp"] for name, key in keys.items()}
        return {name: results[name] if name in results else snapshots[keys[name]].copy()
                for name in names}
