"""Session-local OHLC from observed quote updates, grouped on demand."""
from datetime import datetime, timedelta

from . import contracts, trading_calendar as cal
from .exceptions import CalendarUnavailableError, InvalidTimeframeError
from .quotes import _number

COLUMNS = ["timestamp", "open", "high", "low", "close", "volume", "tick_count",
           "candle_end", "is_closed", "is_short", "is_partial", "observed_minutes"]


def timeframe(value):
    text = str(value).upper()
    if text in ("DAY", "D", "1DAY"):
        return 1440
    text = text.removesuffix("MINUTE")
    if text.isdecimal() and len(text) <= 3 and 1 <= int(text) <= 375:
        return int(text)
    raise InvalidTimeframeError("Use 1–375 minutes or DAY.")


def session(client, name):
    if not contracts.PATTERN.fullmatch(name):
        return "NSE", None, None
    args = client._contract(name)
    _, book = contracts._book(client, "BREEZE:" + args["symbol"], args["product"] == "options")
    return "NFO", args["expiry"], args["expiry"] if book.index else None


class CandleBook:
    """At most one session's minute bars. Synchronization belongs to TickRouter."""
    def __init__(self, segment, expiry, index_expiry):
        self.segment = segment
        self.expiry = expiry
        self.index_expiry = index_expiry
        self.joined = cal._now()
        self.day = None
        self.bars = {}
        self.ignored = 0

    def observe(self, tick, packet):
        when, received = tick["last_trade_time"], tick["received_at"]
        # Never revise sealed minutes, or substitute receipt time for trade time.
        if (when is None or when > received or when.date() != received.date()
                or (self.expiry and when.date() > self.expiry)):
            self.ignored += 1
            return
        minute = when.replace(second=0, microsecond=0)
        if received >= minute + timedelta(minutes=1):
            self.ignored += 1
            return
        if self.day != when.date():
            try:
                if not cal.is_trading_day(when.date()):
                    self.ignored += 1
                    return
                close = cal.session_close(when.date(), self.segment, self.index_expiry)
            except CalendarUnavailableError:
                self.ignored += 1
                return
            self.day = when.date()
            self.opening = datetime.combine(self.day, cal.session_open(self.day), cal.IST)
            self.closing = datetime.combine(self.day, close, cal.IST)
            self.bars.clear()
            self.ignored = 0
        if not self.opening <= when < self.closing:
            self.ignored += 1
            return
        price = tick["ltp"]
        quantity = _number(packet[12 if len(packet) == 21 else 14], quantity=True)
        bar = self.bars.get(minute)
        if bar is None:
            self.bars[minute] = dict(open=price, high=price, low=price, close=price,
                                     first=when, last=when, count=1, quantity=quantity, reset=False)
            return
        bar["count"] += 1
        bar["high"] = max(price, bar["high"])
        bar["low"] = min(price, bar["low"])
        if when < bar["first"]:
            bar.update(first=when, open=price)
        if when >= bar["last"]:
            if quantity is not None and bar["quantity"] is not None and quantity < bar["quantity"]:
                bar["reset"] = True
            bar.update(last=when, close=price, quantity=quantity)

    def snapshot(self, now):
        if self.day != now.date() or not self.bars:
            return None
        return self.opening, self.closing, self.joined, sorted((k, v.copy()) for k, v in self.bars.items())


def frame(snapshot, now, minutes, completed_only):
    import pandas as pd
    if not snapshot:
        return pd.DataFrame(columns=COLUMNS)
    opening, closing, joined, bars = snapshot
    step = timedelta(minutes=minutes)
    buckets = {}
    for minute, bar in bars:
        start = opening + ((minute - opening) // step) * step
        buckets.setdefault(start, []).append(bar)
    records = []
    previous = None
    for start, group in buckets.items():
        end = min(start + step, closing)
        closed = now >= end
        if completed_only and not closed:
            continue
        expected = (end - start) // timedelta(minutes=1)
        partial = joined > start or len(group) < expected
        final = group[-1]["quantity"]
        # TTQ is cumulative. The first observed bucket has no preceding baseline.
        volume = None
        if previous is not None and previous[0] == start and previous[1] is not None:
            baseline = previous[1]
            for bar in group:
                if bar["reset"] or bar["quantity"] is None or bar["quantity"] < baseline:
                    break
                baseline = bar["quantity"]
            else:
                volume = final - previous[1]
        previous = (end, final) if len(group) == expected else None
        records.append([start.replace(tzinfo=None), group[0]["open"], max(b["high"] for b in group),
                        min(b["low"] for b in group), group[-1]["close"], volume,
                        sum(b["count"] for b in group), end.replace(tzinfo=None), closed,
                        minutes != 1440 and end < start + step, partial, len(group)])
    result = pd.DataFrame(records, columns=COLUMNS)
    result["volume"] = pd.array(result["volume"], dtype="Int64")
    return result
