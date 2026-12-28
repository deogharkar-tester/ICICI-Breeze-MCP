# Phase 5 • Market WebSocket streaming

1. Connection management — implemented in 0.5.1
2. Instrument token resolution — implemented in 0.5.2
3. Subscription and unsubscription — implemented in 0.5.3
4. Tick-by-tick LTP and callbacks — implemented in 0.5.4
5. Streaming market depth — implemented in 0.5.5, open-session delivery pending verification
6. In-memory market data cache — implemented in 0.5.6
7. Live candle formation — implemented in 0.5.7
8. Automatic reconnection and resubscription — implemented in 0.5.8
9. Data freshness monitoring — implemented in 0.5.9
10. Final validation — 0.6.0, market-hours delivery pending

## Connect and disconnect

The dedicated BreezeX environment has the optional client installed. In another
environment run `python -m pip install -e '.[websocket]'` from this directory.
REST functionality remains available with the base installation.

```python
from breezex import BreezeX

client = BreezeX()
try:
    print(client.ws_connect(timeout=10))
    print(client.is_ws_connected())
    print(client.get_ws_status())
finally:
    client.ws_disconnect()
```

This opens a market socket using the [ICICI market data protocol](https://api.icicidirect.com/breezeapi/documents/index.html)
and the [SDK streaming endpoint](https://github.com/Idirect-Tech/Breeze-Python-SDK/blob/main/breeze_connect/config.py).
Each client owns one socket and reuses its cached customer session. The socket
timeout controls transport setup and the Socket.IO handshake separately.
It is not a total deadline including REST login, retries and cleanup.

Repeated connect calls reuse a connected socket. Both status methods are
local checks of the Socket.IO client. An open connection does not establish
that market ticks are arriving. The status dictionary includes connected,
status and connected_at (IST, or None when disconnected).

| Status | Meaning |
| --- | --- |
| disconnected | Initial state or explicit close |
| connected | Socket.IO reports a successful connection |
| dropped | Transport reported a disconnect after connection |
| reconnecting | Waiting to retry a lost connection |
| failed | Initial setup or automatic recovery failed |

With default settings, call ws_connect again manually after a drop. Successful session renewal closes
the prior socket. Call ws_connect again to use the renewed session. A rejected
renewal leaves the previous connection in place. Closing the socket preserves
the REST session. Always close in a finally block.

Connecting alone does not subscribe any instruments. Automatic reconnection is opt-in.
The existing examples/live_quotes.py script continues to use REST.

Run `python checks/check_websocket.py` for two short authenticated connections with
explicit cleanup or add `--websocket` to checks/check_breezex.py. On 27 December 2026
both after-hours cycles passed. The source and packaged library each passed
174 tests, with three additional MCP regression tests. Drops, concurrent calls,
login failures and session renewal were exercised offline.

## Automatic instrument token resolution

```python
from breezex import BreezeX

client = BreezeX()
print(client.get_instrument_token("RELIANCE"))          # raw token as text
print(client.get_ws_token("NIFTY"))                     # 4.1!NIFTY 50
print(client.get_ws_token("RELIANCE", feed="depth"))   # 4.2!2885

future = client.get_future_script("NIFTY")
strike = client.get_nearest_strike("NIFTY", 25300)  # example reference price
call = client.get_option_symbol("NIFTY", 0, strike, "CE")
print(client.get_ws_tokens(["BANKNIFTY", "RELIANCE", future, call]))
print(client.get_ws_token("NIFTY", expiry=0, side="CE", strike=strike))
```

Both NSE and NFO use 4.1! for quotes and 4.2! for depth in the
[ICICI Python SDK](https://github.com/Idirect-Tech/Breeze-Python-SDK/blob/main/breeze_connect/breeze_connect.py).
The market token is unrelated to the private login token. Index names and
leading zeros are preserved. Index depth is rejected. Token generation makes
no socket connection, subscription or quote request. Client initialization
can refresh the master as usual.

A batch preserves each distinct input key and fails if any selection is invalid.
Resolve again after a contract rolls. Pass expiry alone for a future or add
side and strike for an option. Contract arguments apply to every batch entry,
so use dated symbols for mixed portfolios. The local lookup requires a fresh
master and rejects inactive expiries, placeholders and ambiguous tokens,
including duplicates across segments. Use client.refresh_instruments() to
refresh stale data. A formatted depth token does not guarantee feed availability.

Run `python checks/check_stream_tokens.py` to check six quote and four depth mappings
against the local instrument DataFrame without joining any feeds.

## Subscribe and unsubscribe

```python
from breezex import BreezeX

client = BreezeX()
future = client.get_future_script("NIFTY")
try:
    client.ws_connect()
    print(client.ws_subscribe(["NIFTY", "RELIANCE", future]))
    print(client.ws_subscribe("RELIANCE", feed="depth"))
    print(client.get_ws_subscriptions())
    print(client.ws_unsubscribe("NIFTY"))
    print(client.ws_unsubscribe_all(feed="depth"))
    print(client.ws_unsubscribe_all())
finally:
    client.ws_disconnect()
```

Use a symbol or iterable of symbols. For derivatives supply dated symbols
from get_future_script or get_option_symbol. A connection is required.
The [Breeze streaming protocol](https://api.icicidirect.com/breezeapi/documents/index.html)
uses join and leave events. The methods return a dictionary of newly emitted
changes. Repeated operations on the same token return an empty dictionary.
Aliases share a room. Removing any alias removes that token for the chosen feed.
Quote and depth requests are independent. ws_unsubscribe_all returns a count.

get_ws_subscriptions returns a copy of locally requested rooms grouped by
quote and depth, with the first normalized name for each token. These are
local Socket.IO emits. The after-hours broker check received no acknowledgement
or tick during the probe. Feed acceptance and tick delivery remain unverified.

The entire batch resolves before sending events. If an emit fails midway,
NetworkError is raised and earlier successful changes remain visible while
connected. Removal by a previously requested name uses its saved token.
Explicit disconnect, detected transport loss and successful session renewal
clear tracking. Subscribe again after a manual reconnect.

Run `python checks/check_subscriptions.py` for a short read-only socket check.
It joins and leaves three quote rooms and one depth room, then disconnects.

## Streaming last traded prices

Run `python examples/live_ticks.py NIFTY BANKNIFTY RELIANCE` during market hours.
Use Ctrl+C to stop or add `--seconds 30` for a bounded check. Quote requests
use the existing WebSocket. The monitor makes no REST price requests.

```python
from breezex import BreezeX

client = BreezeX()
client.set_tick_callback(lambda tick: print(tick["trading_symbol"], tick["ltp"]))
try:
    client.ws_connect()
    client.ws_subscribe(["NIFTY", "RELIANCE"])
    tick = client.wait_for_tick(timeout=10)
    price = client.get_live_ltp("NIFTY", timeout=10)
    print(tick, price, client.get_tick_stats())
finally:
    client.ws_disconnect()
```

The callback receives a dictionary containing trading_symbol (first normalized
subscription name), token, ltp, last_trade_time and received_at. Both times use
IST. Unknown broker timestamps are None. An incoming quote can repeat an earlier
price or trade time. This does not guarantee a new exchange trade or data freshness.
The parser follows the [Breeze tick stream](https://api.icicidirect.com/breezeapi/documents/index.html)
for 21-field NSE and 23-field NFO quote messages. Depth and unknown rooms are ignored.

- wait_for_tick accepts an optional subscribed name. Without one, it waits on
  all quote rooms active when called. get_live_ltp waits for the next matching
  quote and returns a float. Both return None on timeout and never use cached
  prices. Concurrent waiters and the callback can receive the same tick.
- A missing subscription raises ValidationError. A disconnected socket or
  removal of all matching rooms during a wait raises NetworkError.
- A background worker invokes one callback at a time. Keep callbacks short.
  The queue holds 1,024 pending deliveries and discards the oldest on overflow.
  get_tick_stats reports cumulative received, invalid, callback_errors and
  dropped_callbacks. Exceptions from a callback are counted and isolated.
- Replacing the callback or passing None clears pending deliveries. A callback
  already running can finish. Disconnect clears routes, pending events and
  outstanding waits. Callback registration persists across manual reconnects.
  Subscribe again after a manual reconnect.

An after-hours probe on 27 December 2026 connected but received no ticks.
A controlled replay through the installed Socket.IO parser delivered 1,000
synthetic events spanning an index, equity, future and option in order.
Live broker delivery during an open session remains unverified.

## Streaming market depth

Run `python examples/live_depth.py RELIANCE ICICIBANK --seconds 30` with the WebSocket
extra installed. Omit the duration to keep printing until Ctrl+C. Use equities
or listed futures and options. Index depth is unavailable.

```python
from breezex import BreezeX

client = BreezeX()
try:
    client.ws_connect()
    client.ws_subscribe("RELIANCE", feed="depth")
    frame = client.get_live_depth("RELIANCE", levels=5, timeout=10)
    if frame is not None:
        print(frame.to_string(index=False))
    print(client.get_depth_stats())
finally:
    client.ws_disconnect()
```

For continuous updates register `client.set_depth_callback(handler)` before
subscribing. A handler receives one dictionary per valid depth packet. Use
`client.wait_for_depth("RELIANCE", timeout=10)` for the next dictionary.
Both wait methods return None on timeout and never fall back to REST.

Each snapshot has trading_symbol, token, exchange_time (IST or None),
received_at (IST), and levels in broker order. Rows contain level, status,
bid, ask, bid_quantity, ask_quantity, bid_orders, ask_orders and spread.
Spread is ask minus bid at that row. Missing or crossed prices yield no spread.
The DataFrame returns at most the requested 1–5 rows and exposes timestamps,
token and received_levels in attrs. It never fills missing levels with invented
prices. The parser uses the [ICICI SDK depth layout](https://github.com/Idirect-Tech/Breeze-Python-SDK/blob/main/breeze_connect/breeze_connect.py).

The depth worker and its 1,024-event queue are separate from quote delivery.
Registering None disables the depth callback. get_depth_stats reports cumulative
received, invalid, callback_errors and dropped_callbacks. Removing a depth room
does not remove the same instrument's quote room. Rejoin after a manual reconnect.

After-hours subscriptions for RELIANCE, a NIFTY future and a NIFTY call received
no depth events. An offline Socket.IO replay delivered 1,000 synthetic five-level
books alongside 1,000 quote packets without callback errors or drops. The actual
number of live levels and broker delivery still need open-session verification.

## In-memory market data cache

The cache is automatic for subscribed WebSocket feeds. Each client stores one
latest valid event per token and feed in memory. No callbacks are required.
Cache reads do not wait for new messages or issue REST requests.

```python
from time import sleep
from breezex import BreezeX

client = BreezeX()
try:
    client.ws_connect()
    client.ws_subscribe(["NIFTY", "RELIANCE"])
    client.ws_subscribe("RELIANCE", feed="depth")
    for _ in range(10):
        sleep(1)
        print(client.get_cached_ltp("NIFTY"))
        print(client.get_cached_ltp_data(["NIFTY", "RELIANCE"], max_age_seconds=5))
        print(client.get_cached_tick("NIFTY"))
        print(client.get_cached_depth("RELIANCE", levels=2, max_age_seconds=5))
finally:
    client.ws_disconnect()
```

- A miss returns None, including before the first update or after disconnect.
  The batch preserves each distinct input key, with None for missing symbols.
  Use the names or aliases registered in ws_subscribe.
- get_cached_tick returns a private dictionary with last_trade_time and
  received_at. get_cached_depth returns a private DataFrame with exchange_time
  and received_at in attrs. Editing returned values cannot change the cache.
- An optional max_age_seconds limits local time since receipt, measured with
  a monotonic clock. The threshold is inclusive. Omit it for no age limit.
  An old trade can arrive in a new packet. The cache follows arrival order
  and does not verify exchange freshness or whether the market is open.
- Unsubscription clears the matching token and all registered aliases for
  that feed. Disconnect, detected transport loss and successful session
  renewal clear both feeds. clear_live_cache() returns the number of removed
  entries. Pass feed="depth" or feed="quote" to clear one feed. Subscriptions
  remain active and the next valid event repopulates the cache.
- get_live_ltp and get_live_depth continue to wait for a new message.
  Run `python checks/check_live_cache.py` for a five-second read-only check.

## Live candle formation

Run `python examples/live_candles.py NIFTY --timeframe 5` during a session.
Add `--completed-only` to hide running bars or `--seconds 60` to stop after a minute.

```python
from breezex import BreezeX
from time import sleep

client = BreezeX()
try:
    client.ws_connect()
    client.ws_subscribe("NIFTY")
    while client.is_ws_connected():
        bars = client.get_live_candles("NIFTY", 5, completed_only=True)
        if not bars.empty:
            print(bars.tail(1))
        sleep(5)
finally:
    client.ws_disconnect()
```

Quote subscriptions automatically maintain current-session minute bars before
callback delivery. Use 1–375 minutes or DAY. Reads group the same observed
minutes from the scheduled IST session open, ending at the session or index
expiry cutoff. Output timestamps are naive IST, matching historical candles.
Reads never issue REST requests. An active subscription with no eligible ticks
returns an empty DataFrame. Without a quote subscription, validation fails.

- is_closed uses the clock at read time, even when no further tick arrives.
  completed_only=True selects closed intervals. is_short marks a shortened
  intraday closing interval. is_partial marks a late subscription or fewer
  observed minutes than scheduled for the whole bucket. A closed bar can
  still be partial. Even full minute coverage cannot prove every trade arrived.
- tick_count counts quote updates, including repeated prices. Volume uses
  changes in cumulative traded quantity between adjacent observed buckets.
  It is an estimate. The first bucket has no prior baseline. Missing quantities,
  gaps or detected resets can leave volume null. No empty bars are invented.
- Missing, future, out-of-session and previous-minute trade times are ignored.
  Within a minute the earliest trade opens and the latest closes, with receipt
  order breaking timestamp ties. Inspect frame.attrs["ignored_ticks"].
- Unsubscribe, disconnect or a new session resets the series. clear_live_cache
  only clears latest snapshots. There is no automatic historical backfill.

## Automatic reconnection and resubscription

```python
from time import sleep
from breezex import BreezeX

client = BreezeX()
try:
    client.ws_connect(auto_reconnect=True, max_retries=5, retry_delay=1)
    client.ws_subscribe(["NIFTY", "RELIANCE"])
    client.ws_subscribe("RELIANCE", feed="depth")
    while True:
        state = client.get_ws_status()["status"]
        if state not in ("connected", "reconnecting"):
            break
        print(state, client.get_cached_ltp("NIFTY", max_age_seconds=5))
        sleep(1)
finally:
    client.ws_disconnect()
```

- Enable recovery on the initial connection. Repeated calls reuse the active
  policy. Initial connection errors still raise. After a drop, the default
  retry delays are 1, 2, 4, 8 and 16 seconds. The delay doubles up to 30 seconds.
  Choose 1–20 attempts and an initial delay above 0 and at most 30 seconds.
  Each fully restored connection resets the retry budget.
- The worker uses the existing session, resolves the saved aliases against the
  local master and requests each quote and depth room once per attempt. A
  network error during replay closes the partial connection and retries the
  full list. A stale master, expired contract or explicit AuthenticationError
  stops recovery. Check credentials and master freshness before reconnecting
  manually and resubscribing. No automatic session renewal or contract roll.
- During backoff, active subscriptions are empty. Wait until connected to
  change feeds. A handshake or replay in progress can delay lifecycle calls.
  Explicit disconnect and successful session renewal cancel pending retries.
- Callbacks remain registered. Outstanding waits end on loss. Cached prices,
  depth and candles reset. Missed ticks are never backfilled.
- The examples/live_ticks.py, examples/live_depth.py and examples/live_candles.py monitors enable recovery.
  Run `python checks/check_reconnect.py` for a read-only transport interruption test.
  It verifies the replacement socket and local joins. Confirm actual delivery
  separately during market hours.

## Data freshness monitoring

Poll the report on an existing connection. Run `python checks/check_freshness.py`
for a six-second example that prints status changes on both feeds.

```python
quotes = client.get_live_freshness(["NIFTY", "RELIANCE"], max_age_seconds=5)
depth = client.get_live_freshness("RELIANCE", feed="depth", max_age_seconds=3)
print(quotes["NIFTY"]["status"], depth["RELIANCE"]["age_seconds"])
```

Each call returns a dictionary keyed by the names supplied. Omit names to
include all active aliases on the selected feed. Pass explicit names when
monitoring across disconnects because the active list is empty during backoff.
The default feed is quote. The report reads local state without waiting for
a tick. It neither requests replacement quotes nor reconnects a quiet feed.

| Status | Meaning |
| --- | --- |
| waiting / overdue | No valid cached update yet. waiting_seconds exceeds the limit for overdue. |
| fresh / stale | age_seconds since valid receipt is at or below the limit / above it. |
| unsubscribed | Connected without a matching alias on this feed. |
| disconnected / dropped / reconnecting / failed | Current socket state for explicitly requested symbols. |
| missing_timestamp / future_timestamp / stale_exchange | Optional exchange-time check failed on a recent receipt. |

Only fresh sets is_fresh to True. Receipt age uses a monotonic clock and
defaults to a five-second limit. Clearing an existing value restarts its
waiting timer. Invalid packets never refresh the timer. The report includes
feed, token, checked_at, received_at, exchange_time and exchange_age_seconds.
Unavailable times and ages are None. Timestamps use IST.

For quotes, exchange_time is the last trade time. For depth it is the book
timestamp. Set max_exchange_age_seconds to also require a recent, nonfuture
exchange timestamp. Both thresholds accept finite nonnegative seconds.
A quiet instrument or closed market may produce overdue or stale results.
These labels describe observed updates and do not determine market hours.
Use get_cached_ltp or get_cached_depth with max_age_seconds to enforce
receipt age at the time you read a value.

## Final validation

Run `python checks/check_phase5.py` to test connection, local joins, recovery and cleanup.
The script opens a read-only market socket and interrupts that socket once.
Missing data is reported as unverified. During an active NSE session use
`python checks/check_phase5.py --seconds 30 --require-data` to require both quote
callbacks, depth, fresh cache entries and NIFTY candles on each connection.
See [validation results and limitations](VALIDATION_PHASE5.md).
