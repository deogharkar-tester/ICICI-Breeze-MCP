# Phase 3 • Market data and historical candles

BreezeX v0.4.0 • Read-only market data and historical candles.

1. **Multi-symbol prices (v0.3.1, implemented).** Preserve strategy keys, deduplicate resolved contracts, pace requests and provide per-symbol status reports.
2. **Quote detail and freshness (v0.3.2, implemented).** Normalize broker timestamps, bid, ask, volume, OHLC and open interest. Identify missing and stale values using session-aware checks.
3. **Market depth (v0.3.3, implemented).** Check available broker depth levels and expose verified fields in a DataFrame. Report unavailable levels explicitly.
4. **Historical range retrieval (v0.3.4, implemented).** Improve chunk boundaries, detect incomplete results, compare overlapping chunks and handle interrupted downloads.
5. **Timeframes and candle accuracy (v0.3.5, implemented).** Verify resampling across sessions, partial candles, holidays and expiry cutoffs for cash and derivatives.
6. **Historical cache (v0.3.6, implemented).** Reuse completed candles and refresh the latest interval with separate keys per instrument, maturity and timeframe.
7. **Expired derivatives (v0.3.7, implemented).** Retrieve and verify explicitly dated NFO contracts.
8. **Validation and release (v0.4.0, complete).** See the [validation report](VALIDATION_PHASE3.md) and run `python checks/check_phase3.py` for the seven broker checks.

## Multi-symbol examples

```python
from breezex import BreezeX

tsl = BreezeX()
prices = tsl.get_ltp_data(names=["NIFTY", "NIFTY 50", "ICICIBANK"])
print(prices["NIFTY"])

future = tsl.get_future_script("NIFTY")
report = tsl.get_ltp_report(["BANKNIFTY", future], interval=2)
for name, row in report.items():
    print(name, row["status"], row["ltp"], row["ltt"])
```

The [Breeze quote request](https://api.icicidirect.com/breezeapi/documents/index.html)
identifies one contract. Each call resolves inputs before fetching, preserving the
first occurrence of each original spelling. Aliases for a single contract share
one read. Different maturities, sides or strikes are separate reads. Data is
not cached between calls. The default two-second pause occurs between distinct
requests inside one call. Use interval=0 to disable this pause. The process
request budget still applies. Large lists are sequential snapshots and prices
can change during collection.

get_ltp_data returns a dictionary of positive floats or raises on failure.
A zero LTP is now treated as unavailable. get_ltp_report keeps successful rows
when a symbol fails validation or lacks usable data. Failed rows contain a
status code and None for price and time. Authentication, network, throttling
and unclassified broker failures still raise. The optional ltt field is the
raw broker timestamp. An ok status does not establish that the price is recent.

Run `python checks/check_ltp.py` for a read-only broker check.

## Advanced quotes and data freshness

```python
from breezex import BreezeX, StaleQuoteError

client = BreezeX()
frame = client.get_quotes_df(["NIFTY", "RELIANCE", client.get_future_script("NIFTY")])
print(frame[["trading_symbol", "ltp", "last_trade_time", "age_seconds", "freshness"]])
try:
    quote = client.get_advanced_quote("NIFTY", max_age_seconds=30, require_fresh=True)
except StaleQuoteError as exc:
    print(exc)
```

Both methods accept the same contract arguments as `get_quote()`, which still returns
the original broker record. Run `python checks/check_quotes.py` for a read-only mixed batch.
The DataFrame preserves distinct input names, shares alias requests, waits two
seconds between contracts by default and checks all ages at batch completion.
A missing positive LTP or a request failure stops the batch.

- `last_trade_time` comes from Breeze `ltt`. Both it and `checked_at` use IST.
  `age_seconds` measures time since the last trade. It cannot establish feed latency
  or how recently the bid and ask were updated. Keep the system clock synchronized.
- `is_fresh` requires a trade in the current scheduled continuous session with age
  between zero and `max_age_seconds` inclusive (default 60). The standard NSE cash
  session is used without stock-specific auction cutoffs. NFO uses index expiry
  cutoffs for recognized indices. Unscheduled halts are outside the calendar.
- `is_stale` only tests whether a known age exceeds the limit. Check `is_fresh`
  for eligibility. Other freshness results include `stale`, `outside_session`,
  `market_closed`, `calendar_unavailable`, `missing_timestamp`, `invalid_timestamp`
  and `future_timestamp`. Strict mode rejects any result except `fresh`.
- Prices include `open`, `high`, `low`, `previous_close`, `ltp`, signed `change`
  and `change_pct` relative to previous close. Zero or unavailable bid and ask
  prices are missing. Spread is ask minus bid when both are valid and uncrossed.
  Bid and ask quantities, volume and open interest retain reported zeros.
  Missing fields remain null. No separate option-chain request is made.

## Market depth

```python
from breezex import BreezeX

client = BreezeX()
future = client.get_future_script("NIFTY")
depth = client.get_market_depth(future, levels=5)
print(depth[["level", "bid_quantity", "bid", "ask", "ask_quantity", "spread", "status"]])
```

One [Breeze REST quote](https://api.icicidirect.com/breezeapi/documents/index.html)
provides the best bid and offer. The default is one row. Requesting 1–5 levels
returns that many rows with levels 2–5 marked `unsupported` and numeric fields
left null. No streaming subscription is created. Contract arguments follow
`get_quote()`. A valid LTP is unnecessary.

Level 1 reports `available` for two uncrossed prices and both quantities,
`partial` for missing quantities, `bid_only` or `ask_only` for one price,
`unavailable` for neither and `crossed` when bid exceeds ask. Spread is
ask minus bid only for two uncrossed prices. Reported zero quantities are
preserved. The IST `checked_at` is local receipt time. Even an available
snapshot may contain old prices after hours. Run `python checks/check_depth.py`
for a read-only check.

## Historical range retrieval

```python
from breezex import BreezeX

client = BreezeX()
bars = client.get_long_term_historical_data(
    "NIFTY", "INDEX", 1, "2026-12-22", "2026-12-24", strict=True)
print(bars.attrs["history"])
```

Both history methods accept `strict=False` by default. Dates are inclusive IST.
Requests span at most 2, 10 or 365 calendar days for 1-minute, 5-minute
or daily source candles respectively. Adjacent requests repeat a
session where the window allows it. Matching duplicates count once before
aggregation. Conflicting values or responses reaching 1,000 rows raise
`IncompleteHistoryError` in either mode.

The history metadata reports request count, duplicates removed, source interval
and missing completed source candles by date. Strict mode raises
`IncompleteHistoryError` for gaps. No candles are invented. Instruments with
infrequent trades, dates before listing and holidays outside the bundled
calendar can produce gaps. Outside supported years the schedule assumes
weekdays, excluding special weekends. The check uses scheduled session
hours and excludes unfinished intervals from the expected count.

If a chunk raises a BreezeX error, the original exception carries
`partial_data` (rows preceding the failed window) and `resume_from` (inclusive
ISO date). For a transient interruption, retry from that date with the same
end date and fixed contract, then concatenate the prefix and retry result.
The prefix has not passed a strict coverage check. With caching enabled, verified sessions before the failed window are also saved.
A completed range failing strict coverage is a separate error without a
resume point. Run `python checks/check_history.py` for a read-only broker check.

## Timeframes and candle accuracy

```python
from breezex import BreezeX

client = BreezeX()
bars = client.get_long_term_historical_data(
    "NIFTY", "INDEX", 60, "2026-12-22", "2026-12-24",
    include_quality=True, completed_only=True, strict=True)
print(bars[["timestamp", "candle_end", "close", "source_count", "expected_count", "is_short"]])
```

Both history methods accept integer minutes from 1 through 375, numeric strings,
forms like "15minute", and "DAY", "D" or "1DAY". Intraday requests use
five-minute candles for multiples of five and one-minute candles otherwise.
This can increase request counts for 30-minute multiples. Daily candles come
from the daily endpoint. Each session starts a new grid at the scheduled open.
Aggregation uses first open, maximum high, minimum low, final close, summed
volume and final open interest when supplied.

- `include_quality=True` adds the exclusive scheduled end in naive IST, observed
  and expected source counts, and three flags. `is_short` marks a session-end
  interval shorter than requested. `is_closed` compares its end with the time
  just before retrieval. `is_complete` additionally checks source coverage,
  alignment, OHLC bounds and nonnegative volume. Coverage is measured at the
  source interval, without inspecting trades inside a broker bar.
- `completed_only=True` retains complete candles, including short closing
  candles. For example, a 60-minute NSE candle starting at 15:15 needs three
  five-minute bars when the session ends at 15:30. A wholly absent candle
  appears only in the coverage report. No synthetic candles are inserted.
- Both options default to false. Strict mode rejects invalid OHLCV or off-grid
  intraday timestamps and still checks completed source slots before filtering.
  Combine it with completed_only to exclude forming bars.

Run `python checks/check_timeframes.py` for a read-only comparison with one-minute
NIFTY history on 24 December 2026.

## Historical caching

```python
from breezex import BreezeX

client = BreezeX()
args = ("NIFTY", "INDEX", 15, "2026-12-22", "2026-12-24")
first = client.get_long_term_historical_data(*args, use_cache=True)
again = client.get_long_term_historical_data(*args, use_cache=True)
print(again.attrs["history"])
fresh = client.get_long_term_historical_data(*args, refresh_cache=True)
```

Both history methods default to direct requests. Set `use_cache=True` to read
and write verified source candles. Set `refresh_cache=True` to bypass reads
and replace eligible sessions, including after broker corrections. This flag
enables writes on its own. Past sessions have no automatic expiration.

The cache key includes the resolved Breeze contract (exchange, symbol, product,
actual expiry, side and strike) and source interval. For example, 15-minute and
hourly requests can reuse the same five-minute data. Each call recomputes
aggregation, quality and strict coverage checks. Files contain timestamps and
candle fields only. They are stored under `<instrument_dir>/history-v1/`
(default `~/.breezex/instruments/history-v1/`) with checksums and atomic replacement.

- Complete past sessions can be served without a history request. Gaps between
  cached dates are fetched separately. Sparse past sessions are retried.
- Today’s intraday cache keeps only a completed, contiguous prefix. Requests
  refetch its last interval and the remaining session. Today's daily candle is
  always fetched. A failed refresh raises the broker error.
- If a request fails partway, rerun the original call with `use_cache=True`.
  Verified sessions before the failed window are reusable.
- `frame.attrs["history"]["requests"]` counts history calls. The nested `cache`
  dictionary reports full `hit_days`, `reused_rows`, `written_days` and disk or
  checksum `errors`. An unreadable entry triggers a fetch. Write failures leave
  downloaded results usable.

Run `python checks/check_history_cache.py` to compare cold, repeated, extended and
forced-refresh results in a temporary folder.

## Expired derivatives

```python
from breezex import BreezeX

client = BreezeX()
future = client.get_expired_historical_data(
    "NIFTY 23 NOV 2026 FUT", 5, "2026-11-23", "2026-11-23")
call = client.get_expired_historical_data(
    "NIFTY", 15, "2026-12-21", "2026-12-22",
    expiry="2026-12-22", side="CE", strike=25300, use_cache=True)
put = client.get_expired_historical_data(
    "NIFTY 22 DEC 2026 25300 PE", "DAY", "2026-12-22", "2026-12-22")
print(call.attrs["contract"], call.attrs["history"])
```

Supply a fully dated symbol alone or the underlying and explicit expiry.
Omit both side and strike for futures. Use CE/CALL or PE/PUT and a positive
strike for options. Expiry indices and yearless symbols are rejected. The
inclusive range must end by expiry. The helper accepts today's expiry after
its scheduled close in IST. It resolves the underlying without requiring
the derivative in today's master. For renamed underlyings supply the historical
Breeze stock code. There is no automatic rollover or historical listing lookup.

Each returned broker row must match exchange, underlying, product and expiry.
Options must also match side and strike. A mismatch raises InvalidResponseError.
The DataFrame includes open interest when supplied. The same timeframe,
quality, strict and cache flags apply as for historical ranges. Verified
data uses a separate verified-nfo cache directory. With default flags,
an empty result raises MarketDataUnavailableError. Strict coverage gaps
raise IncompleteHistoryError. Broker errors retain their original types.

The read-only check on 27 December 2026 returned these regular-session counts.

| NIFTY expiry session | 1 minute | 5 minutes | Daily |
|---|---:|---:|---:|
| 23 Nov 2026 future | 385 | 77 | 1 |
| 22 Dec 2026 25300 call | 375 | 75 | 1 |
| 22 Dec 2026 25300 put | 375 | 75 | 1 |

The 25300 call also returned 51 complete 15-minute bars across 21–22 December.
These checks establish availability for these examples only. Retention, other
contracts, historical symbol changes and thinly traded strikes may affect
coverage. Run `python checks/check_expired.py` to repeat the nine expiry-day checks.
