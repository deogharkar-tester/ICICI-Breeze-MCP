"""Ordered, in-memory watchlists and read-only strategy snapshots."""
from collections.abc import Mapping
from dataclasses import replace

from . import automation_signals, trading_calendar as calendar
from .exceptions import MarketDataUnavailableError, ValidationError
from .symbol_mapper import normalize


def _key(name):
    if not isinstance(name, str) or not name.strip():
        raise ValidationError("Supply a nonempty watchlist name.")
    return name.strip().casefold()


def _symbols(items):
    if isinstance(items, str):
        items = [items]
    if not isinstance(items, (list, tuple)) or not items:
        raise ValidationError("Supply a symbol or a nonempty list or tuple of symbols.")
    return tuple(dict.fromkeys(normalize(item) for item in items))


def _hold(definition, reason):
    return dict(name=definition.name, symbol=definition.symbol, timeframe=definition.config.timeframe,
                signal="HOLD", reason=reason, candle_end=None, values={})


def _live(engine, record, client, freshness):
    definition = record.definition
    symbol, config = definition.symbol, definition.config
    if not freshness.get(symbol, {}).get("is_fresh"):
        return _hold(definition, "STALE_FEED")
    closed = config.trigger == "CANDLE_CLOSE"
    tick = None
    if not closed:
        tick = client.get_cached_tick(symbol, max_age_seconds=config.max_age_seconds)
        if not tick or tick.get("last_trade_time") is None:
            return _hold(definition, "NO_DATA")
    bars = client.get_live_candles(symbol, config.timeframe, completed_only=closed)
    if not closed:
        if client.get_cached_tick(symbol, max_age_seconds=config.max_age_seconds) != tick:
            return _hold(definition, "TICK_CHANGED")
        tick = dict(tick, last_trade_time=calendar._local(tick["last_trade_time"]))
    event = automation_signals.evaluate(engine, record, bars, calendar._local(None), tick=tick)
    event.update(trigger=config.trigger, is_closed=closed)
    return event


class WatchlistMixin:
    def _watchlist(self, name):
        item = self._watchlists.get(_key(name))
        if item is None:
            raise ValidationError("Unknown watchlist.")
        return item

    def create_watchlist(self, name, symbols):
        key = _key(name)
        members = _symbols(symbols)
        with self._lock:
            if key in self._watchlists:
                raise ValidationError("Watchlist already exists.")
            self._watchlists[key] = (name.strip(), members)
            self._checkpoint()
            return members

    def list_watchlists(self):
        with self._lock:
            return dict(self._watchlists.values())

    def get_watchlist(self, name):
        with self._lock:
            return self._watchlist(name)[1]

    def add_to_watchlist(self, name, symbols):
        with self._lock:
            label, old = self._watchlist(name)
            members = tuple(dict.fromkeys(old + _symbols(symbols)))
            self._watchlists[_key(name)] = (label, members)
            self._checkpoint()
            return members

    def remove_from_watchlist(self, name, symbols):
        with self._lock:
            label, old = self._watchlist(name)
            remove = set(_symbols(symbols))
            if not remove.issubset(old):
                raise ValidationError("Symbol missing from watchlist.")
            members = tuple(s for s in old if s not in remove)
            self._watchlists[_key(name)] = (label, members)
            self._checkpoint()
            return members

    def delete_watchlist(self, name):
        with self._lock:
            members = self.get_watchlist(name)
            del self._watchlists[_key(name)]
            self._checkpoint()
            return members

    def scan_watchlist(self, name, strategy, client=None, *, candles=None, at=None):
        """Preview a strategy per symbol without consuming triggers or changing subscriptions."""
        if (client is None) == (candles is None) or (client is not None and at is not None):
            raise ValidationError("Supply a live client or offline candles with optional at.")
        with self._lock:
            members = self.get_watchlist(name)
            record = self._registration(strategy)
            if record.rules is None:
                raise ValidationError("Configure signal rules first.")
            if client is not None and not self.get_market_status(strategy)["eligible"]:
                raise ValidationError("Live scans require a running strategy during market hours.")
        config = record.definition.config
        results = {}
        if client is None:
            if not isinstance(candles, Mapping):
                raise ValidationError("Supply candles keyed by symbol.")
            data = {normalize(k): v for k, v in candles.items()}
            if len(data) != len(candles):
                raise ValidationError("Duplicate candle symbols.")
            when = calendar._local(at)
        elif members:
            freshness = client.get_live_freshness(list(members), max_age_seconds=config.max_age_seconds,
                                                  max_exchange_age_seconds=config.max_age_seconds)
        for symbol in members:
            definition = replace(record.definition, symbol=symbol)
            candidate = replace(record, definition=definition)
            try:
                if client is not None:
                    event = _live(self, candidate, client, freshness)
                elif symbol in data:
                    event = automation_signals.evaluate(self, candidate, data[symbol], when)
                else:
                    event = _hold(definition, "NO_DATA")
            except MarketDataUnavailableError:
                event = _hold(definition, "NO_DATA")
            except ValidationError as exc:
                event = dict(_hold(definition, "INVALID_DATA"), error=str(exc))
            results[symbol] = event
        if client is not None:
            with self._lock:
                if self._registration(strategy) is not record or not self.get_market_status(strategy)["eligible"]:
                    raise ValidationError("Strategy or market changed during scan. Retry the scan.")
                now = calendar._local(None)
            # Earlier symbols may age out while later ones are being evaluated.
            for symbol, event in results.items():
                if event["reason"] != "EVALUATED":
                    continue
                end = event["candle_end"]
                stamp = event.get("last_trade_time")
                age = (now - stamp if stamp else now.replace(tzinfo=None) - end).total_seconds()
                feed = freshness[symbol]
                expired = any(not 0 <= (now - feed[key]).total_seconds() <= config.max_age_seconds
                              for key in ("received_at", "exchange_time") if feed.get(key) is not None)
                if (expired or not 0 <= age <= config.max_age_seconds
                        or (stamp and now.replace(tzinfo=None) >= end)):
                    results[symbol] = _hold(replace(record.definition, symbol=symbol), "STALE_FEED")
        return results
