# Phase 6 • Order validation

Point 1 in 0.6.1 adds an immutable OrderPreview and a local validator.
It does not log in, reserve funds, simulate fills, or submit orders.

```python
from breezex import BreezeX, BreezeXError

client = BreezeX()
try:
    preview = client.validate_order(
        "RELIANCE", exchange="NSE", transaction_type="BUY",
        quantity=1, order_type="LIMIT", price="1400.00",
        product_type="CASH", validity="DAY",
    )
    print(preview.stock_code, preview.tick_size, preview.market_open)
except BreezeXError as error:
    print(error.status, str(error))
```

Run `python checks/check_orders.py` with a fresh local instrument master for examples
without credentials. Normal client construction may refresh the master.
Validation itself uses local data. Missing or stale data requires a refresh.

- Use a listed NSE EQ symbol or a dated NFO symbol from get_future_script
  or get_option_symbol. Quantity is a positive integer in units, divisible by
  the listed lot size. Expired contracts and index spot orders are rejected.
- Product is inferred as CASH, FUTURES or OPTIONS. DELIVERY aliases CASH.
  If supplied, product_type must match. No intraday mapping is assumed.
- LIMIT accepts DAY or IOC. STOPLOSS (alias SL) is a DAY stop-limit preview.
  For BUY, price must be at least trigger_price. For SELL it must be at most
  trigger_price. LIMIT rejects trigger_price. Prices are positive rupee
  amounts aligned exactly to the tick. No automatic rounding is performed.
  NSE cash tick inference requires a consistent corresponding stock futures tick.
- The local calendar supplies market_open at checked_at. Pass
  require_market_open=True to reject previews outside continuous trading.
  This flag cannot detect live halts. The validator does not check margin,
  holdings, freeze limits, price bands, live trigger distance or broker eligibility.
  A preview is neither an order ID nor a guarantee of broker acceptance.

The supported subset follows the [Breeze order reference](https://api.icicidirect.com/breezeapi/documents/index.html).
Market, Margin, Option Plus and BTST are outside this validator. Broker
prerequisites for live routing are outside Point 1. See Point 3 for placement.

## Point 2 • Trading modes in 0.6.2

Mode selection alone never submits orders. LIVE placement requires a second confirmation. Account and data methods
continue to use their usual sources, including real account reads in PAPER.

```python
from breezex import BreezeX

client = BreezeX()
print(client.get_trading_mode())  # PAPER
request = dict(tradingsymbol="RELIANCE", exchange="NSE", transaction_type="BUY",
               quantity=1, order_type="LIMIT", price="1400.00")
preview = client.validate_order(**request)
print(preview.trading_mode, preview.market_open)

try:
    client.set_trading_mode("LIVE", confirm_live=True)
    if preview.market_open:
        print(client.validate_order(**request).trading_mode)
finally:
    client.set_trading_mode("PAPER")
```

Each new client starts in PAPER. The setting lives in memory and is shared
by threads using that client. Use separate clients for independent strategies.
A successful session renewal restores PAPER. A failed renewal leaves the
current mode intact. Changing modes does not reconnect the market socket.

The setter returns the selected uppercase mode. Names ignore case and
surrounding spaces. LIVE requires the boolean True for confirm_live every
time. Invalid input raises ValidationError without changing the mode.
Validation snapshots the mode at the start of each call. Existing previews
keep their original trading_mode. In LIVE, previews always require a scheduled
open session, even when require_market_open=False. This local calendar check
cannot confirm that a broker would accept an order.

Run `python checks/check_trading_modes.py` to exercise both settings offline with
dummy credentials. Run `python checks/check_orders.py` for local instrument previews.

## Point 3 • Order placement in 0.6.3

**LIVE placement can send a real order.** Only use your own eligible personal
setup. Read [ICICI's personal-use restrictions](https://www.icicidirect.com/faqs/fno/how-can-i-use-a-third-party-platform-to-trade-via-breeze-api)
and [Breeze requirements](https://api.icicidirect.com/breezeapi/documents/index.html)
before enabling it. ICICI prohibits third-party trading integrations and
requires a registered static IP. This client cannot verify eligibility,
static IP registration or activity across other processes.

### Paper example

```python
from breezex import BreezeX

client = BreezeX()
order_id = client.place_order(
    "RELIANCE", exchange="NSE", transaction_type="BUY", quantity=1,
    order_type="LIMIT", price="1400", paper_price="1399.90",
)
print(order_id, client.get_paper_order(order_id))
```

Run `python checks/check_placement.py` for an offline test with a fresh instrument
master. The example prices are synthetic. All Point 1 input checks apply.
The order ID starts with PAPER-. get_paper_order returns a snapshot with
order_id, immutable order preview, status, fill_price and triggered.
get_orderbook still reads the broker account. Simulations are client-local,
in memory and lost on restart. They never convert into live orders.

- paper_price represents one synthetic trade at placement. Without it,
  the simulator checks the client's quote cache for the exact subscribed
  symbol. It does not subscribe or make a REST quote request. The cache
  entry and its trade timestamp must each be at most five seconds old.
- BUY fills at an observed price at or below its limit. SELL fills at or
  above its limit. A stop-limit must first reach its trigger in the action
  direction. Once triggered, the limit stays active even after a price gap.
- Unmatched IOC is CANCELLED. Unmatched DAY stays OPEN and can match on
  subsequent fresh same-day quote ticks, including after mode switches.
  A date change is detected on lookup or the next matching symbol update
  and marks an open order EXPIRED. This simulation allows offline examples
  outside trading hours. It uses the IST calendar date for DAY lifetime.
  Fills are all-or-none at the observed price. There is no simulated queue,
  liquidity, fee, margin, partial fill or portfolio accounting.

### Live submission

Both `set_trading_mode("LIVE", confirm_live=True)` and the keyword
`confirm_live=True` on each place_order call are required. The default
placement confirmation is False. A mismatch in either mode rejects the
request. Never pass paper_price in LIVE. Validation runs again after
authentication and the request budget wait. The calendar must be open.
Changing mode or renewing the session does not cancel a submitted order.

A successful POST returns the broker order ID. This acknowledges placement
only. Check execution separately. The shared process budget allows up to
ten placement attempts in a rolling second. The broker's combined limit
also covers other order actions. The order POST is never automatically
retried. Catch OrderOutcomeUnknown before BrokerError and reconcile against
the broker order book before taking further action. An absent response does
not imply rejection. See Point 13 for local duplicate protection.

Live payloads and error handling were tested with mocks. No real order was
placed. Version 0.6.3 had no live cancellation or modification, no automatic
reconciliation, and no local checks for funds, holdings or venue price bands.
Use the broker's own interface to manage outstanding live orders.

## Point 4 • Order modification in 0.6.4

Run `python checks/check_modification.py` with a fresh instrument cache. It uses
dummy credentials and synthetic prices. No broker requests are made.

```python
from breezex import BreezeX

client = BreezeX()  # PAPER
key = client.place_order("RELIANCE", exchange="NSE", transaction_type="BUY",
                         order_type="LIMIT", quantity=1, price=1399, paper_price=1400)
client.modify_order(key, quantity=2, price=1400, paper_price=1400)
print(client.get_paper_order(key))
```

- Supply the order ID and at least one changed field among quantity, price,
  trigger_price, order_type and validity. Quantity means total units.
  Omitted fields keep their existing values. Changing STOPLOSS to LIMIT
  clears the trigger. Changing LIMIT to STOPLOSS requires a trigger.
  Instrument, exchange, product and side stay fixed.
- Open paper orders are rechecked against paper_price or a fresh cached
  trade. An edit can fill the order immediately or cancel an unmatched IOC.
  Already activated paper stops keep their trigger. Closed orders reject edits.
- LIVE requires the same client and login session that placed the order,
  LIVE mode and confirm_live=True on each call. The method checks the
  broker's order details and only accepts matching, fully pending orders
  from the same trading date. Partial executions, missing detail fields,
  external changes and unsupported statuses prevent modification.
- The [Breeze modification endpoint](https://api.icicidirect.com/breezeapi/documents/index.html)
  receives a single signed PUT using the shared order rate limit. The order
  can still fill between the detail check and the PUT. Success returns the
  same ID and does not establish execution. An ambiguous response raises
  OrderOutcomeUnknown and disables further edits to that ID in this client.
  Reconcile through the broker before taking action. No automatic write retry.
- Live requests were tested with mocks only.

## Point 5 • Single-order cancellation in 0.6.5

Run `python checks/check_cancellation.py` with a fresh local instrument master. This
offline example uses synthetic prices and dummy credentials.

```python
from breezex import BreezeX

client = BreezeX()
order_id = client.place_order("RELIANCE", exchange="NSE", transaction_type="BUY",
                              quantity=1, order_type="LIMIT", price=1399, paper_price=1400)
client.cancel_order(order_id)
print(client.get_paper_order(order_id)["status"])  # CANCELLED
```

Only open paper orders can be cancelled. Cancellation removes the order
from tick matching while retaining the record. A second cancellation or
a subsequent modification raises ValidationError.

LIVE requires the original client and session, LIVE mode and an explicit
`confirm_live=True` on the cancellation call. BreezeX uses the exchange
from the original order. It checks current broker details before sending
one signed DELETE to the [order endpoint](https://api.icicidirect.com/breezeapi/documents/index.html).
Unverified, changed or terminal orders are rejected locally. For a partial
execution only the remaining units can be cancelled. Existing fills and
positions are unaffected. Cancellation does not require a fresh instrument
master or a scheduled open session. Broker rules still apply.

Success returns the same order ID. A fill can race with the cancellation.
Verify final status and executed quantity using the broker order book.
The write is never retried automatically. A timeout, unreadable response
or mismatched acknowledgement raises OrderOutcomeUnknown. Both success
and an unknown outcome block further writes for this ID in this client.
Reconcile directly with the broker if the outcome is unclear.
Live cancellation has been tested with mocked responses only.

## Point 6 • Order status and tracking in 0.6.6

Run `python checks/check_order_status.py` with a fresh local master for an offline
paper example. For an existing order ID, use the following read methods.

```python
print(client.get_order_status(order_id))
details = client.get_order_details(order_id)
print(details["filled_quantity"], details["pending_quantity"])
final = client.wait_for_order(order_id, timeout=30, poll_interval=1)
if final is None:
    print("Still unconfirmed. Check status before taking action.")
else:
    print(final["status"], final["filled_quantity"])
```

- PAPER IDs always use the current client's local records. Live IDs use the
  [Breeze order detail endpoint](https://api.icicidirect.com/breezeapi/documents/index.html)
  even when the client has switched back to PAPER. This includes IDs after
  cancellation and ambiguous edits. After renewal, restart or for an external
  broker ID, pass exchange="NSE" or exchange="NFO" explicitly. A lookup
  cannot authorize a write. No status call submits, edits or cancels an order.
- get_order_status returns a string. get_order_details returns a new dictionary
  with order_id, exchange, trading_mode, status, raw_status, is_terminal,
  quantity, filled_quantity, pending_quantity, cancelled_quantity and checked_at
  (IST). Unavailable quantities are None. Partial fill quantities are derived
  from total, pending and cancelled units only when the status supports it.
- wait_for_order polls until terminal or returns None at timeout. Zero checks
  once. Defaults are 30 seconds and one second between reads. In-flight reads,
  retries and rate-limit waits may exceed the polling deadline. Read errors
  propagate. A session change stops live polling. No background job is started.
- Unknown broker labels map to UNKNOWN and stay nonterminal. A missing,
  ambiguous or mismatched record raises InvalidResponseError. Check raw_status
  for the original broker label. Final status alone does not establish a full fill.

| Nonterminal | Terminal |
| --- | --- |
| REQUESTED, QUEUED, OPEN, TRIGGER_PENDING | FILLED, CANCELLED, REJECTED, EXPIRED |
| FROZEN, PARTIALLY_FILLED, UNKNOWN | PARTIALLY_FILLED_CANCELLED, PARTIALLY_FILLED_EXPIRED |

Broker tracking was tested with mocked responses only.

## Point 7 • Execution prices and trade details in 0.6.7

Run `python checks/check_tradebook.py` with a fresh local instrument master for an
offline paper example. For a previously placed order use

```python
price = client.get_execution_price(order_id)
if price is not None:
    print("Average fill price", price)
print(client.get_tradebook(order_id=order_id))
print(client.get_tradebook(mode="PAPER"))
```

- get_execution_price returns a Decimal in rupees, weighted by executed units
  across reported fills. It excludes fees and unfilled quantity. None means
  no fills were reported. It does not imply an order is still open. Check
  get_order_status separately. Later fills can change the average.
- get_tradebook(order_id=...) returns individual fills. Paper IDs always use
  the client's in-memory records. Broker IDs use a read-only request even
  in PAPER mode. Specify exchange="NSE" or "NFO" for external IDs or after
  session renewal. Order-specific lookups cannot be combined with dates or mode.
- get_tradebook() defaults to the current trading mode. PAPER includes both
  exchanges. LIVE defaults to NSE. The read-only call
  `client.get_tradebook("NFO", mode="LIVE")` reads broker data without
  enabling live writes. The default window starts at midnight IST and ends
  now. Supply timezone-aware start and end timestamps for another window.
- Results are fresh DataFrames. The [Breeze trade list](https://api.icicidirect.com/breezeapi/documents/index.html)
  reports average_cost. The order-specific trade detail endpoint reports
  execution_price per fill. Both use quantity for units. Live date, time
  and fee fields retain broker formatting. Only selected trade fields are
  included. Paper timestamps record the local simulation time in IST.
- Invalid prices, quantities, conflicting order IDs, exchange mismatches or
  repeated execution identifiers raise InvalidResponseError. Empty results
  retain the columns. Live queries have been tested with mocked responses.

## Point 8 • Stop-loss orders in 0.6.8

Run `python checks/check_stoploss.py` with a fresh local master to test the
paper lifecycle offline. This example uses a synthetic reference price.

```python
from breezex import BreezeX

client = BreezeX()
key = client.place_stoploss_order(
    "RELIANCE", exchange="NSE", transaction_type="SELL", quantity=2,
    trigger_price=1390, price=1389, paper_price=1400,
)
print(client.get_order_status(key))  # TRIGGER_PENDING
client.modify_order(key, trigger_price=1392, price=1391, paper_price=1400)
client.cancel_order(key)
```

The helper submits a standalone DAY stop-limit through the same validation,
paper matching and live submission path as place_order(order_type="STOPLOSS").
Specify the actual order side. It does not inspect positions, infer a quantity,
link to an entry or automatically cancel another order. A standalone order
can create a new position if the intended exposure is absent.

| Order side | Paper trigger | Required limit (price) |
| --- | --- | --- |
| SELL | Observed price at or below trigger_price | At or below trigger_price |
| BUY | Observed price at or above trigger_price | At or above trigger_price |

The trigger activates a limit order. A SELL stop at 1390 with limit 1389
can remain unfilled if the price jumps to 1387. In PAPER, get_order_status
and get_order_details now report TRIGGER_PENDING for untriggered stops,
including those placed through place_order. After activation an unfilled
stop reports OPEN. get_paper_order retains OPEN and the triggered flag.
A triggered paper stop cannot have its trigger changed. Omit paper_price
to use the existing fresh quote matching rules. No feed is subscribed
automatically.

LIVE requires explicit mode selection and confirm_live=True on each write.
Never pass paper_price in LIVE. Live status follows broker responses and
may not distinguish trigger activation. Check the [Breeze order reference](https://api.icicidirect.com/breezeapi/documents/index.html).
Only stop-limit orders are supported. Broker acceptance and live fills
were not tested. Reconcile uncertain submissions before taking further action.

## Point 9 • Target orders in 0.6.9

Run `python checks/check_target.py` with a fresh local master for offline paper
placement, modification, execution and cancellation.

```python
from breezex import BreezeX

client = BreezeX()
key = client.place_target_order(
    "RELIANCE", exchange="NSE", transaction_type="SELL", quantity=2,
    target_price=1410, paper_price=1400,
)
print(client.get_order_status(key))  # OPEN
client.modify_order(key, price=1405, paper_price=1406)
print(client.get_execution_price(key))  # 1406
```

A target is a standalone LIMIT order. SELL accepts the limit or higher.
BUY accepts the limit or lower. A marketable limit may fill immediately.
There is no separate trigger. Specify exactly one of target_price and price
at placement. Use price for modification. The default validity is DAY.
An unmatched paper IOC cancels immediately. Omit paper_price for the
existing fresh quote simulation. Paper matching does not model liquidity.

**A target and a stop-loss are independent.** BreezeX does not check your
position, infer the exit side, or cancel the other order when one fills.
An outstanding order could open a new position. Check order status and
remaining exposure before taking further action.

LIVE uses the [Breeze limit order endpoint](https://api.icicidirect.com/breezeapi/documents/index.html)
with the same mode, confirmation, session, tick and lot checks as place_order.
No paper_price is allowed in LIVE. Live requests were tested with mocks only.

## Point 10 • Trailing stop-loss management in 0.6.10

Run `python checks/check_trailing_stoploss.py` with a fresh local master for an
offline BUY and SELL example. The client evaluates one observation per call.
It starts no background task. The last accepted stop remains unchanged
when the strategy stops calling the method.

```python
from breezex import BreezeX

client = BreezeX()
key = client.place_stoploss_order(
    "RELIANCE", exchange="NSE", transaction_type="SELL", quantity=1,
    trigger_price=1390, price=1389, paper_price=1400,
)
for ltp in (1401, 1405, 1403, 1408):
    changed = client.trailing_stoploss(key, trail_amount=10, step=2, paper_price=ltp)
    order = client.get_paper_order(key)["order"]
    print(changed, order.trigger_price, order.price)
```

- trail_amount is the positive rupee distance per unit. step is the minimum
  improvement required, defaulting to one tick. Both must be exact tick
  multiples. A qualifying move uses the full improvement. Returns the order
  ID on amendment and None when no tightening is warranted.
- SELL uses reference minus distance and only raises the trigger. BUY uses
  reference plus distance and only lowers it. The signed limit-to-trigger
  gap and quantity stay unchanged. For the example above the triggers are
  1390, 1395, 1395 and 1398. A stop-limit may trigger without filling.
- paper_price is a synthetic calculation input only. A price already at
  or past the current trigger raises ValidationError. To simulate actual
  trigger and fill events use the quote stream. Activated paper stops,
  closed orders and ordinary limits cannot be trailed.
- Without paper_price, subscribe to the exact trading symbol first. Both
  receipt and trade timestamps must be fresh within five seconds.
  StaleQuoteError means no usable quote was available. No REST fallback.
- The loop below assumes a connected PAPER client, a subscribed symbol
  and an existing open paper stop. A fill can race with the status check.
  Handle exceptions and inspect current order state before resuming.

```python
while client.get_order_status(key) == "TRIGGER_PENDING":
    if client.wait_for_tick("RELIANCE", timeout=5) is None:
        break
    client.trailing_stoploss(key, trail_amount=10, step=2)
```

LIVE requires confirm_live=True on each call. Only the original client
session can amend the stop. A potential improvement triggers the normal
broker order check and a second quote evaluation before a single signed
[modification request](https://api.icicidirect.com/breezeapi/documents/index.html).
A skipped update does not confirm broker status. The order could trigger
during the request. Reconcile uncertain outcomes directly with the broker.
Live behavior was tested only with mocks. No automatic position sizing,
linked target cancellation or broker-hosted trailing is provided.

## Point 11 • Position exits and square-off in 0.6.11

Run `python checks/check_exits.py` using a fresh local instrument master. This offline
example uses dummy credentials and synthetic execution prices.

```python
from breezex import BreezeX

client = BreezeX()
client.place_order("RELIANCE", exchange="NSE", transaction_type="BUY",
                   quantity=5, order_type="LIMIT", price=1400, paper_price=1400)
key = client.exit_position("RELIANCE", quantity=2, price=1405, paper_price=1405)
print(client.get_order_status(key))
remaining = client.exit_all_positions({"RELIANCE": 1410}, paper_prices={"RELIANCE": 1410})
print({name: client.get_order_status(oid) for name, oid in remaining.items()})
```

- exit_position infers SELL for a long and BUY for a short. Omit quantity
  to request the entire net quantity. Partial exits use positive units and
  must respect lot sizes. An exit order cannot be amended to increase units.
- exit_all_positions requires an exact mapping of trading symbols to limit
  prices for all open positions in scope. An optional exchange="NSE" or
  exchange="NFO" narrows the scope. An empty mapping returns an empty
  dictionary when flat. Prices and quantities are validated before submission.
  Both methods accept validity="DAY" (default) or "IOC".
- PAPER uses net simulated fills in this client. Supply paper_price for a
  single exit or paper_prices for a batch to simulate fills. Otherwise the
  normal WebSocket matching rules apply. get_positions still reads the real
  broker account. A pending order for the instrument blocks exit. Stops and
  targets are never automatically cancelled.
- LIVE requires explicit LIVE mode and confirm_live=True on the call.
  The scope is the broker's portfolio positions, including positions outside
  this strategy. Holdings are not separately liquidated. Only uniquely
  identifiable NSE EQ cash and NFO futures/options positions are supported.
  The implementation checks broker orders and refreshes the position before
  each signed [square-off request](https://api.icicidirect.com/breezeapi/documents/index.html).
  Live requests have only been tested with mocked responses.
- A returned ID acknowledges submission. Check fills and remaining positions.
  There is no atomic batch or exchange-enforced reduce-only guarantee. Other
  orders can change exposure between verification and execution. A DAY exit
  can remain open and an IOC may leave units outstanding.
- A batch stops at the first failure. If earlier orders were acknowledged,
  BatchExitError exposes submitted (symbol to ID), failed_symbol and cause.
  An OrderOutcomeUnknown requires broker reconciliation and blocks further
  exit submissions for that symbol in this session. Do not blindly replay
  a batch. These local safeguards do not span clients or restarts.

## Point 12 • Batch cancellation in 0.6.12

Run `python checks/check_cancel_all.py` with a fresh instrument cache. The example
uses dummy credentials and synthetic paper fills. It leaves the simulated
entry filled and cancels its pending stop and target.

```python
# On an existing PAPER client, choose the scope you need.
cancelled_ids = client.cancel_all_orders(exchange="NSE", tradingsymbol="RELIANCE")
print(cancelled_ids)
```

Omit both filters for all pending orders in the current mode. The optional
exchange and exact trading symbol filters apply together. For derivatives use
the dated trading symbol. A successful call returns a list of acknowledged
order IDs or an empty list when no eligible orders remain.

**Stops, targets and pending exits are included.** Cancelling a protective
stop can leave an open position unprotected. Filled units remain in the
position. Cancellation never submits an offsetting trade.

- PAPER only affects the current client's in-memory orders. Trigger-pending
  stops are eligible. Filled, expired and already cancelled orders are skipped.
- LIVE requires confirm_live=True and covers only orders tracked for writes
  in this client's current login session. Orders from other clients, earlier
  sessions and orders blocked after an uncertain write are outside this scope.
  Check the broker order book separately for these. No account-wide discovery
  is performed.
- The batch takes a snapshot, checks each broker order, skips terminal states
  and cancels remaining units of eligible partial fills. Requests are sequential
  and share the process rate limit. A fill can race with cancellation. Verify
  final states with the broker. Live behavior was tested with mocks only.
- On a failure before any acknowledgement the original error propagates.
  Otherwise BatchCancellationError exposes acknowledged, failed_order_id,
  unattempted and cause. The batch stops without rolling back prior requests.
  A timeout can mean the cancellation reached the broker. Reconcile before
  taking further action. The library never retries a cancellation write.

## Point 13 • Duplicate prevention in 0.6.13

Run `python checks/check_order_safety.py` for a concurrent offline test with a fresh
local master. The following PAPER example represents one trading signal.

```python
from breezex import BreezeX

client = BreezeX()
order = dict(tradingsymbol="RELIANCE", exchange="NSE", transaction_type="BUY",
             quantity=1, order_type="LIMIT", price=1400, paper_price=1400,
             idempotency_key="demo-entry-001")
first = client.place_order(**order)
again = client.place_order(**order)
assert first == again
```

- Without a key, an identical placement within five seconds of acknowledgement
  raises DuplicateOrderError. Its order_id identifies the earlier submission.
  The comparison uses normalized mode, exchange, symbol, side, product, type,
  quantity, limit, trigger and validity. Synthetic paper_price is excluded.
  Rapid identical exits are also checked. This short window does not detect
  outstanding orders indefinitely.
- place_order, place_stoploss_order and place_target_order accept a local
  idempotency_key. Use one stable printable string of 1–128 characters per
  intent. Reuse it across retries. A distinct key explicitly allows an
  intentional repeated order, even inside the five-second window. Generating
  a new key for every attempt defeats this protection.
- A valid replay returns the original ID, including after cancellation or
  modification. It does not place a replacement. Changing the order fields
  with the same key raises ValidationError. Keys never reach the broker.
  Normal mode confirmation and validation still apply. PAPER and LIVE use
  separate records. The ledger remains in memory across session renewal,
  but renewed sessions do not inherit write access to earlier live orders.
- A live placement or square-off with uncertain outcome blocks further
  submissions for the same instrument, exchange and side on that client,
  even with another key or price. Check the broker order book and fills.
  There is no automatic unlock. Modification and cancellation keep their
  existing per-ID uncertainty safeguards. A definite rejection permits a
  fresh attempt. Interrupting a write also disables repeat submissions.
- Local safeguards apply to calls on a single BreezeX instance only. They
  cannot guarantee exactly-once broker execution. New clients, separate
  processes and restarts do not share the ledger. Persist strategy intent
  and reconcile broker state before resuming after interruption. Live
  behavior was tested with mocked responses only.

## Point 14 • Real-time order updates in 0.6.14

Run `python checks/check_order_updates.py` with a fresh local master to exercise
paper callbacks offline. This example shows how to listen while the same
client places or manages paper orders.

```python
from breezex import BreezeX

client = BreezeX()

def on_order(update):
    print(update["order_id"], update["status"], update["filled_quantity"])

client.subscribe_order_updates(on_order, mode="PAPER")
try:
    input("Listening for orders on this client. Press Enter to stop. ")
finally:
    client.unsubscribe_order_updates()
```

- Each subscription replaces the previous callback. The source defaults to
  the trading mode at subscription time and stays fixed until resubscribed.
  Explicit mode="LIVE" opens the separate account-wide [order notification
  socket](https://api.icicidirect.com/breezeapi/documents/index.html). This
  read-only subscription does not enable LIVE writes. Install the websocket
  extra for LIVE. No market subscription is required.
- PAPER delivers the resulting state for each placement, edit and cancellation.
  An immediate fill arrives as PLACED with status FILLED. Later trade ticks
  can produce TRIGGERED and FILLED. Expiry is reported when the simulator
  observes it. Failed requests and idempotent replays produce no placement.
- Each event includes order_id, trading_mode, event, status, raw_status,
  is_terminal, exchange, stock_code, transaction_type, quantity, filled_quantity,
  pending_quantity, cancelled_quantity and received_at (IST). Missing quantities
  can be None. LIVE event is UPDATE. The raw broker status code is mapped to
  the tracking labels. No account IDs, credentials or raw packets are forwarded.
- A background worker delivers events serially in local arrival order. Keep
  callbacks short. get_order_update_status() exposes mode, status, queued,
  received, delivered, callback_errors, dropped and invalid. Counters are
  cumulative. At 1024 queued events the oldest is dropped. Unsubscribe clears
  queued callbacks. A running callback may finish. Successful login renewal
  stops the subscription. ws_disconnect() only controls market data.
- LIVE retries unexpected disconnects by default with five attempts. Use
  auto_reconnect=False to disable. Initial handshake errors raise. No replay
  or exactly-once guarantee is provided. Reconcile gaps, duplicate messages
  and unknown states with get_order_details or get_orderbook. Notifications
  never grant order modification or cancellation rights. Live delivery has
  only been tested with mocked Socket.IO packets.

## Point 15 • Final validation in 0.7.0

From the BreezeX source directory run `python checks/check_phase6.py`. This test uses
a temporary instrument master, dummy credentials, fixed session time and
synthetic prices. It blocks broker requests and socket connections.
No user credential file or daily instrument refresh is required.

Run `python -m unittest tests.test_orders tests.test_placement tests.test_order_updates tests.test_phase6`
for the focused suite, including mocked live requests. See the
[validation report](VALIDATION_PHASE6.md) for results and remaining limits.
