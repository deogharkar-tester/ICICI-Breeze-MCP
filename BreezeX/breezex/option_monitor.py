"""Read-only monitoring of a fixed option basket from one stream cache read."""
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from math import gcd
from time import sleep

from . import trading_calendar as calendar
from .exceptions import InvalidExpiryError, MarketDataUnavailableError, ValidationError
from .orders import _price
from .quotes import validate


class PremiumMonitor:
    """Track resolved option symbols without changing subscriptions or order state."""

    def __init__(self, plan, client, spot_price, premiums, deltas, max_skew_seconds):
        if max_skew_seconds is not None:
            validate(max_skew_seconds, True)
        self._client = client
        self._plan = plan
        self._skew = max_skew_seconds
        # Only dynamic premium/Delta selectors need quotes during contract selection.
        select = any(leg.premium is not None or (leg.delta is not None and deltas is None)
                     for leg in plan.legs)
        rows = plan.resolve_legs(client, spot_price=spot_price, premiums=premiums if select else None,
                                 deltas=deltas)
        fields = ("symbol", "instrument", "strike", "expiry", "direction", "lots", "lot_size", "units", "tick_size")
        self._rows = {name: {key: row[key] for key in fields}
                      for name, row in rows.items() if row["instrument"] != "EQ"}
        self._scale = gcd(*(row["lots"] for row in self._rows.values()))
        expiry = min(date.fromisoformat(row["expiry"]) for row in self._rows.values())
        close = calendar.session_close(expiry, "NFO", expiry if plan.config.exchange == "INDEX" else None)
        self._end = datetime.combine(expiry, close, calendar.IST)

    @property
    def symbols(self):
        return tuple(row["symbol"] for row in self._rows.values())

    def snapshot(self, *, premiums=None):
        """Value all pinned legs from fresh ticks or a complete supplied symbol-to-price map."""
        if premiums is not None and not isinstance(premiums, Mapping):
            raise ValidationError("Supply premiums by trading symbol.")
        limit = self._plan.config.max_age_seconds
        ticks = self._client._stream.ticks.cached(self.symbols, limit) if premiums is None else None
        now = calendar._now()
        if now >= self._end:
            raise InvalidExpiryError("A monitored option expired. Resolve a new basket.")
        legs, stamps = {}, []
        combined = gross = net = Decimal(0)
        for name, row in self._rows.items():
            symbol = row["symbol"]
            stamp = None
            if premiums is None:
                tick = ticks.get(symbol)
                stamp = tick.get("last_trade_time") if tick else None
                if (not isinstance(stamp, datetime) or stamp.utcoffset() is None
                        or not 0 <= (now-stamp).total_seconds() <= limit):
                    raise MarketDataUnavailableError(f"Missing or stale tick for {symbol}.")
                stamps.append(stamp)
                value = tick.get("ltp")
            else:
                value = premiums.get(symbol)
            if value is None:
                raise MarketDataUnavailableError(f"Missing premium for {symbol}.")
            price = _price(value, row["tick_size"], symbol)
            amount = -price * row["units"]
            combined += price * (row["lots"] // self._scale)
            gross += abs(amount)
            net += amount
            legs[name] = dict(row, premium=price, net_premium=amount, last_trade_time=stamp)
        span = (max(stamps) - min(stamps)).total_seconds() if stamps else None
        if self._skew is not None and span is not None and span > self._skew:
            raise MarketDataUnavailableError("Option timestamps exceed max_skew_seconds.")
        synthetic = None
        if len(legs) == 2:
            pair = {row["instrument"]: row for row in legs.values()}
            if set(pair) == {"CE", "PE"}:
                call, put = pair["CE"], pair["PE"]
                if call["strike"] == put["strike"] and call["expiry"] == put["expiry"]:
                    synthetic = call["strike"] + call["premium"] - put["premium"]
        return dict(name=self._plan.name, symbol=self._plan.symbol, checked_at=now, legs=legs,
                    source="CACHED" if premiums is None else "SUPPLIED", quote_span_seconds=span,
                    combined_premium=combined, gross_premium=gross, net_premium=net,
                    synthetic_futures_price=synthetic)

    def updates(self, *, interval_seconds=1, samples=None):
        """Yield periodic cache snapshots or explicit unavailability until stopped."""
        if type(interval_seconds) not in (int, float) or not 0 < interval_seconds <= 86400:
            raise ValidationError("Use a positive polling interval up to 86400 seconds.")
        if samples is not None and (type(samples) is not int or samples < 1):
            raise ValidationError("Supply a positive whole sample count or None.")
        baseline = None
        count = 0
        while samples is None or count < samples:
            if count:
                sleep(interval_seconds)
            count += 1
            try:
                report = self.snapshot()
            except MarketDataUnavailableError as exc:
                yield dict(status="UNAVAILABLE", checked_at=calendar._now(), reason=str(exc))
                continue
            keys = ("combined_premium", "net_premium", "synthetic_futures_price")
            if baseline is None:
                baseline = {key: report[key] for key in keys}
            report["change"] = {key: report[key] - baseline[key] for key in keys if baseline[key] is not None}
            report["status"] = "OK"
            yield report
