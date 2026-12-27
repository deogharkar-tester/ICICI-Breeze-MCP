# Phase 5 • Market WebSocket streaming

1. Connection management — implemented in 0.5.1
2. Instrument token resolution — implemented in 0.5.2
3. Subscription and unsubscription — implemented in 0.5.3
4. Tick-by-tick prices
5. Market depth subject to broker support
6. In-memory market data cache
7. Live candle formation
8. Automatic reconnection and resubscription
9. Data freshness monitoring
10. Final validation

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
| failed | Setup failed. The connect call raises a BreezeX error |

Call ws_connect again manually after a drop. Successful session renewal closes
the prior socket. Call ws_connect again to use the renewed session. A rejected
renewal leaves the previous connection in place. Closing the socket preserves
the REST session. Always close in a finally block.

Connecting alone does not subscribe any instruments. Automatic reconnection is disabled.
The existing live_quotes.py script continues to use REST.

Run `python check_websocket.py` for two short authenticated connections with
explicit cleanup or add `--websocket` to check_breezex.py. On 27 December 2026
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

Run `python check_stream_tokens.py` to check six quote and four depth mappings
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
clear tracking. Subscribe again after reconnecting.

Run `python check_subscriptions.py` for a short read-only socket check.
It joins and leaves three quote rooms and one depth room, then disconnects.
