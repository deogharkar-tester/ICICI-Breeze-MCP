# BreezeX

BreezeX is a Python library for trading and backtesting with the ICICI Direct Breeze API.
Use it to fetch market data, analyse options, test strategies on historical candles,
and manage orders and positions.

BreezeX is an independent project. **Order execution defaults to PAPER mode.**
Switching to LIVE allows real orders and position exits. Review
[ICICI Direct's restrictions on third-party trading integrations](https://www.icicidirect.com/faqs/fno/how-can-i-use-a-third-party-platform-to-trade-via-breeze-api)
before connecting your account. Keep your API secret and session token private.

## Features

- **Market data** — Fetch live prices, historical candles, market depth and streaming ticks.
- **Options analytics** — Explore option chains, select ATM, ITM and OTM strikes, and calculate implied volatility and Greeks.
- **Technical indicators** — Build signals with moving averages, RSI, MACD, Supertrend and other indicators.
- **Order management** — Place, modify, cancel and track orders. Manage stop-loss, target and trailing exits.
- **Portfolio and risk** — Track holdings, positions, funds and P&L. Set daily loss and trade limits.
- **Backtesting** — Replay historical candles, simulate costs and compare strategies across a portfolio.

## What's new in 0.10.0

The new `BacktestEngine` runs offline with your own candles. Test intraday,
positional and multi-leg options strategies, then inspect the trades and equity curve.

- [Build a strategy](#backtest-strategy-definition-and-execution) and [simulate orders](#simulated-order-execution).
- [Compare parameters](#strategy-parameter-optimization-and-grid-search) and [test on unseen data](#walk-forward-optimization-and-out-of-sample-validation).
- [Export trade reports](#trade-logs-and-detailed-backtest-reports) and [interactive charts](#equity-curve-drawdown-charts-and-backtest-visualization).

## Installation

Use Python 3.11 or newer. From the BreezeX source directory, create a virtual
environment and install the library with WebSocket support.

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -e '.[websocket]'
```

For REST and offline backtesting only, use `python3 -m pip install -e .`.
To upgrade an existing editable installation, update the source and repeat
the install command in your active environment.

## Quick start

### Run an offline backtest

This example uses three synthetic candles. It requires no API credentials.
The first close triggers a buy at the next open of ₹100. The final close
exits at ₹103, giving a simulated ₹30 profit on ten units with zero costs.

```python
import pandas as pd
from breezex import BacktestEngine

bars = pd.DataFrame({
    "timestamp": pd.date_range("2026-01-05 09:15", periods=3, freq="min"),
    "open":  [98, 100, 101],
    "high":  [99, 102, 104],
    "low":   [97, 100, 100],
    "close": [99, 101, 103],
})

bt = BacktestEngine(initial_capital=100000)
bt.prepare_backtest_data(bars)
bt.set_entry_conditions(("close", "==", 99))
bt.set_trading_session(settle_at_end=True)
result = bt.run_backtest(execute_orders=True, quantity=10)
print(result.NET_PNL.iloc[-1])  # 30.00
```

### Fetch live market prices

After [configuring your credentials](#authentication), run this read-only example.

```python
from breezex import BreezeX

client = BreezeX()
print(client.get_ltp_data(names=["NIFTY", "ICICIBANK"]))
```

For historical candles and option chains, see [Market data](#market-data).
For a longer read-only demo, run `python3 examples/example.py`.

## In development • Strategy automation

Phase 10, Points 1–25 add configuration, registration, lifecycle controls,
market-hour checks, scheduling, signal confirmation, watchlist scans, multi-timeframe rules, candle or tick signal callbacks and optional PAPER execution with protective exits, dynamic sizing, re-entry limits, single-leg F&O routing, multi-leg options, concurrent strategy polling and portfolio and strategy risk controls, explicit single-instrument LIVE bindings, optional SQLite crash recovery, broker reconciliation after reconnects, a strategy execution journal, alerts and a monitoring dashboard in the source checkout and editable install. The packaged 0.10.0 release predates this feature.
`StrategyEngine` supports the existing indicator methods and requires no
credentials for offline use. Registration alone does not start feeds or place orders.

```python
from breezex import StrategyEngine

bot = StrategyEngine(mode="PAPER", timeframe=5, warmup_bars=30)
bot.configure_strategy(max_age_seconds=15)
draft = bot.build_strategy("NIFTY_EMA", "NIFTY", exchange="INDEX", timeframe=15)
print(draft.config.timeframe)  # 15
print(bot.get_strategy_config()["timeframe"])  # 5
bot.reset_strategy_config()
```

| Setting | Default | Accepted values |
| --- | --- | --- |
| `mode` | PAPER | Registration starts in PAPER. LIVE requires a separate confirmed binding. |
| `timeframe` | 5 | 1–375 minutes or DAY |
| `trigger` | CANDLE_CLOSE | CANDLE_CLOSE or TICK |
| `warmup_bars` | 0 | Nonnegative integer |
| `max_age_seconds` | 60 | Finite nonnegative seconds |

Signal cycles enforce warm-up and freshness checks for both triggers.
`build_strategy()` returns a frozen `StrategyDefinition` with a frozen
`StrategyConfig` snapshot. Optional exchange labels are NSE, INDEX and NFO.
Symbols are normalized locally without checking the instrument master.
The name is a label and does not select trading rules.

`configure_strategy()` validates the entire change before applying it.
`get_strategy_config()` returns a detached dictionary. Reset restores the
constructor defaults and leaves existing drafts unchanged.

Run `.venv/bin/python -B checks/check_strategy_config.py` for the offline check.

### Strategy registration and lifecycle

Each `StrategyEngine` keeps its own in-memory registry. Use `create_strategy()`
to build and register in one step, or pass a draft to `register_strategy()`.
Names are unique within an engine, ignoring case and surrounding whitespace.

```python
from breezex import StrategyEngine

bot = StrategyEngine(timeframe=5)
bot.create_strategy("NIFTY_EMA", "NIFTY", exchange="INDEX")
draft = bot.build_strategy("BANK_RSI", "BANKNIFTY", exchange="INDEX", timeframe=15)
bot.register_strategy(draft)

print([s.name for s in bot.list_strategies()])
bot.disable_strategy("NIFTY_EMA")
bot.update_strategy("NIFTY_EMA", timeframe=10)
print(bot.get_strategy_status("NIFTY_EMA"))  # DISABLED, revision 3
bot.enable_strategy("NIFTY_EMA")
print(bot.get_strategy("nifty_ema").config.timeframe)  # 10
saved = bot.unregister_strategy("BANK_RSI")
```

- New entries start as `REGISTERED`, revision 1. Disabling keeps the
  definition available for inspection and edits. Enabling restores
  `REGISTERED`. Neither state implies that a strategy is running.
- `update_strategy()` accepts symbol, exchange and configuration fields.
  Each actual definition or status change increments the revision once.
  Invalid and repeated changes leave the revision unchanged.
- `get_strategy()` returns an immutable snapshot. `list_strategies()` returns
  definitions in registration order. Changes to engine defaults affect
  future drafts only.
- `unregister_strategy()` returns the removed definition. Registering it
  again starts a fresh revision history. Enable checkpoints to retain entries across restarts.

Run `.venv/bin/python -B checks/check_strategy_registry.py` for the offline example.

### Start, pause, resume and stop

`start()` makes a strategy eligible for manual cycles. No scheduler,
background worker, broker connection or order execution starts automatically.

```python
from breezex import StrategyEngine

bot = StrategyEngine()
bot.create_strategy("NIFTY_EMA", "NIFTY", exchange="INDEX")
bot.create_strategy("BANK_RSI", "BANKNIFTY", exchange="INDEX")
bot.start()
bot.pause("BANK_RSI")
print(bot.run_once(lambda draft: draft.symbol))  # {'NIFTY_EMA': 'NIFTY'}
bot.resume("BANK_RSI")
print(bot.get_strategy_status("BANK_RSI"))  # RUNNING, revision 4
bot.stop()
```

| Method | Eligible states | Result |
| --- | --- | --- |
| `start()` | REGISTERED, STOPPED | RUNNING |
| `pause()` | RUNNING | PAUSED |
| `resume()` | PAUSED | RUNNING |
| `stop()` | RUNNING, PAUSED | STOPPED |

Pass a name to return one status dictionary. Repeating the target state
leaves its revision unchanged. Other invalid transitions raise
`ValidationError`. Omit the name to change all eligible entries and return
only the changed statuses in registration order. Disabled strategies stay
disabled. Stop running or paused entries before editing, enabling, disabling
or unregistering them. Stopping preserves the definition and does not
cancel broker orders or close positions.

`run_once(callback)` calls your synchronous function with each running
definition in registration order. It returns a dictionary of names and
callback results. Newly started or restarted entries wait until the next
cycle. Pause and stop skip pending work and allow already dispatched
callbacks to finish. Concurrent or nested cycles on one engine are
rejected. Callback exceptions end the cycle and propagate to the caller.
The next cycle can run again. Use trusted callbacks, since they execute
your Python code directly.

Run `.venv/bin/python -B checks/check_strategy_lifecycle.py` for the offline demo.

### Market hours and trading days

Use `run_market_cycle()` to process only running strategies during their
scheduled exchange sessions. Use `run_once()` for unrestricted manual tests.
Neither method schedules recurring work. Closing time skips callbacks and
leaves the strategy's lifecycle state unchanged.

```python
from breezex import StrategyEngine

bot = StrategyEngine()
bot.create_strategy("NIFTY_EMA", "NIFTY", exchange="INDEX")
bot.start()
print(bot.get_next_trading_day("2026-01-23"))  # 2026-01-27
print(bot.get_market_status("NIFTY_EMA", at="2026-01-27T09:15"))
print(bot.run_market_cycle(lambda s: s.symbol, at="2026-01-27T09:15"))
# {'NIFTY_EMA': 'NIFTY'}
```

Omit `at` to check the clock before each dispatch. A supplied timestamp fixes
the whole cycle for reproducible offline tests. Naive timestamps use IST.
Opening time is inclusive and closing time is exclusive. Status includes
`opens_at`, `closes_at`, `is_trading_day`, `is_market_open`, `eligible` and
`market_state` (BEFORE_OPEN, OPEN, AFTER_CLOSE, NON_TRADING_DAY or EXPIRED).

- An omitted exchange uses NSE cash hours. Use `cas=True` only for eligible
  NSE cash securities. For NFO index derivatives pass `exchange="NFO"` and
  the listed `index_expiry` date. Without that date the engine applies
  ordinary NFO hours and cannot detect index contract expiry.
- `StrategyEngine` also exposes `is_market_open()`, `is_trading_day()`,
  `get_holidays()`, `get_previous_trading_day()`, `get_next_trading_day()`
  and `get_trading_days_between()`.
- The [bundled calendar](docs/CALENDAR.md) covers 2026–2027 and special
  sessions. Unknown years or pending session hours raise
  `CalendarUnavailableError`. The schedule does not track live halts,
  changed exchange notices or feed freshness.

Run `.venv/bin/python -B checks/check_strategy_market_hours.py` for the offline example.

### Time-based strategy scheduling

Attach a schedule before starting a strategy. Use a recurring interval
or one or more fixed daily times in IST. A schedule is separate from the
indicator timeframe and does not guarantee a candle has closed.

```python
from breezex import StrategyEngine

bot = StrategyEngine()
bot.create_strategy("Trend", "NIFTY", exchange="INDEX")
bot.create_strategy("Review", "BANKNIFTY", exchange="INDEX")
bot.schedule_strategy("Trend", interval_minutes=5, start_time="09:30", end_time="15:15")
bot.schedule_strategy("Review", times=["09:35", "14:30"])
bot.start()

def process(strategy):
    return strategy.symbol

print(bot.run_pending(process, at="2026-01-27T09:35:10"))
# {'Trend': 'NIFTY', 'Review': 'BANKNIFTY'}
print(bot.run_pending(process, at="2026-01-27T09:35:40"))  # {}
```

Use a fresh engine for real-time polling after simulated timestamps.
Omit `at` to check the current time before each callback. To poll
continuously, call `bot.run_scheduler(process, poll_seconds=1)` in the
foreground. It blocks until interrupted, a callback raises or you call
`bot.stop_scheduler()` from a callback or another thread. Stopping the
poller leaves strategy states unchanged. Stopping a strategy leaves the
poller running. Manual cycles cannot overlap the polling loop.

- Only RUNNING strategies with a schedule and an open exchange session
  are eligible. Intervals use 1–1440 whole minutes from the specified start
  or session opening each day. The end time is exclusive. Fixed times use
  HH:MM or naive minute-precision time objects.
- A due minute is claimed before dispatch. A late poll within that minute
  can still run. Missed minutes and failed callbacks are never retried.
  Callbacks run sequentially, so slow callbacks can cause missed slots.
- Inspect `bot.get_strategy_schedule("Trend")` for the most recent claimed
  minute. Stop a running or paused strategy before editing its schedule or
  calling `bot.clear_strategy_schedule("Trend")`. The last claimed minute
  survives schedule edits and lifecycle changes within a registration.
  Unregistering discards it. Checkpoints retain it across restarts.
- `run_once()` and `run_market_cycle()` bypass schedule checks. Scheduling
  invokes your callback only. It does not connect feeds or submit orders.

Run `.venv/bin/python -B checks/check_strategy_schedule.py` for the offline demo.

### Real-time indicator signals

Set rules before starting the strategy. The engine accepts the same
indicator mappings and conditions used by the indicator and backtesting APIs.

```python
from breezex import StrategyEngine

bot = StrategyEngine(timeframe=1, warmup_bars=21, max_age_seconds=60)
bot.create_strategy("Trend", "NIFTY", exchange="INDEX")
bot.set_signal_rules(
    "Trend", indicators={"ema": [9, 21], "rsi": [14]},
    entry=[("EMA_9", "crossover", "EMA_21"), ("RSI_14", ">", 60)],
    exit=("EMA_9", "crossunder", "EMA_21"),
)
bot.start()
```

With an existing connected BreezeX client subscribed to NIFTY quotes,
read the current snapshot on demand or inside a scheduled callback.

```python
event = bot.get_live_signal("Trend", client)
print(event["signal"], event["reason"], event["values"])
```

- `get_signal_rules(name)` returns a copy. Stop the strategy before
  replacing rules. Lists use AND. Nested AND and OR groups are supported.
- Live reads require a running strategy and an open scheduled session.
  They check quote receipt age, exchange age and completed candle age.
  The current session must supply enough complete candles for warm-up.
  The first configured number of bars cannot signal. Partial candles and
  intraday gaps restart indicator history.
- A reason of EVALUATED means the rules produced BUY, SELL, HOLD or
  CONFLICT. Other reasons such as NO_DATA, WARMUP, INCOMPLETE, STALE_FEED,
  STALE_CANDLE and INACTIVE return HOLD. A repeated read may return the same
  signal. No order is placed. This method does not subscribe automatically.
- For an offline preview, use `bot.evaluate_signal("Trend", candles, at=...)`
  with a DataFrame containing timestamp, candle_end, is_closed, close and
  the inputs needed by your indicators. Supply the intended IST evaluation
  time. Preview checks candle freshness but bypasses lifecycle, exchange
  hours and live quote checks.

Run `.venv/bin/python -B checks/check_strategy_live_signals.py` to exercise
the quote-to-signal path with a simulated WebSocket and no broker account.

### Candle-close and tick-based callbacks

Use a connected BreezeX client with an existing NIFTY quote subscription.
The engine reads the subscription without replacing the client's tick callback.
The following example evaluates the same rules on completed and forming candles.

```python
from breezex import StrategyEngine

bot = StrategyEngine(timeframe=1)
for trigger in ("CANDLE_CLOSE", "TICK"):
    bot.create_strategy(trigger, "NIFTY", exchange="INDEX", trigger=trigger)
    bot.set_signal_rules(trigger, indicators={"sma": [2]},
                         entry=("close", ">", "SMA_2"),
                         exit=("close", "<", "SMA_2"))
bot.start()

def show(event):
    print(event["name"], event["signal"], event["values"])
    return event["signal"]

# With your subscribed client, run one cycle or the foreground loop.
# results = bot.run_signal_cycle(client, show)
# bot.run_signal_loop(client, show, poll_seconds=0.5)
```

- `run_signal_cycle()` returns callback results by strategy name.
  `run_signal_loop()` repeats until interrupted, a callback fails or
  `bot.stop_scheduler()` is called from a callback or another thread.
  Stopping the loop preserves the subscription and strategy states.
- CANDLE_CLOSE dispatches each newly observed completed candle at most once.
  The final candle closing exactly at the market close is outside the
  eligible session. TICK evaluates the forming candle with the sampled
  LTP as its close. Its values can change before the candle closes.
  Indicator periods still count candles. Tick events include `ltp` and
  `last_trade_time`. Both triggers include `trigger` and `is_closed`.
- Polling samples the latest snapshot. Updates between polls can be missed.
  Older ticks and repeated price values at the same exchange timestamp
  are skipped. A changed tick during the candle read waits for another poll.
  Events are claimed before calling user code. Enable checkpoints to retain claims across restarts.
- Only running strategies with rules and an open market are evaluated.
  A configured time schedule further limits dispatch to one evaluated
  event per due minute. Without a schedule each new observation qualifies.
  BUY, SELL, HOLD and CONFLICT events can reach the callback. Warm-up and
  stale data do not. By default, repeated signal directions on different events are
  possible. Order execution requires an explicit binding.

Run `.venv/bin/python -B checks/check_strategy_triggers.py` to compare the
two triggers offline using simulated WebSocket quotes.

### Multi-timeframe strategy execution

Use one subscription and evaluate a one-minute strategy against completed
five-minute and fifteen-minute indicators.

```python
from breezex import StrategyEngine

engine = StrategyEngine(timeframe=1)
engine.create_strategy("trend", "NIFTY", exchange="INDEX")
engine.set_signal_rules(
    "trend",
    timeframes={5: {"sma": [2]}, 15: {"ema": [2]}},
    entry=[("close", ">", "TF5_SMA_2"), ("close", ">", "TF15_EMA_2")],
    exit=("close", "<", "TF5_SMA_2"),
)
engine.start()
# With an existing subscribed BreezeX client
engine.run_signal_cycle(client, print)
```

Each higher interval must be a distinct intraday multiple of the base
interval, up to 375 minutes. Supply OHLC data for offline previews with
`evaluate_signal()`. Higher bars start at the session open and require
complete base candles. The live cache covers the current session only.
This example needs 30 minutes of aligned history before both averages
are ready. Gaps or partial bars interrupt warm-up.

The base trigger controls callback timing. With `trigger="TICK"` the
base price can change within a candle. Higher indicators use only bars
closed by the tick time. For candle-close strategies the cutoff is the
base candle end. Inspect `event["timeframe_ends"]` for the higher candle
end times in IST and `event["values"]` for the prefixed indicators.

Run `.venv/bin/python -B checks/check_strategy_timeframes.py` offline.

### Multi-instrument scanning and watchlists

Apply one strategy to several symbols with the same exchange, session
and expiry settings. Use separate strategies for different market hours.

```python
from breezex import StrategyEngine

engine = StrategyEngine(timeframe=1)
engine.create_watchlist("Banks", ["ICICIBANK", "HDFCBANK"])
engine.add_to_watchlist("Banks", "SBIN")
engine.create_strategy("trend", "ICICIBANK", exchange="NSE")
engine.set_signal_rules("trend", indicators={"sma": [20]},
                        entry=("close", ">", "SMA_20"),
                        exit=("close", "<", "SMA_20"))
engine.start()

# Use a connected BreezeX client with quote subscriptions for these symbols.
results = engine.scan_watchlist("Banks", "trend", client)
for symbol, event in results.items():
    print(symbol, event["signal"], event["reason"])
```

- Watchlists live in memory. Names ignore case and symbols retain their
  first position after normalization. Use `get_watchlist(name)`,
  `list_watchlists()`, `remove_from_watchlist(name, symbols)` and
  `delete_watchlist(name)` to inspect and edit them.
- Live scans require a running strategy during market hours. They sample
  each symbol sequentially with the configured tick or candle trigger.
  Scans are read-only snapshots independent of schedules. They may repeat
  signals and never consume callbacks, change subscriptions or route orders.
- For offline closed-candle previews use
  `engine.scan_watchlist("Banks", "trend", candles=frames, at=when)`
  with a symbol-to-DataFrame mapping and an IST decision time. No start
  or connection is needed. Check each result's reason for missing, invalid,
  stale or warming-up data before interpreting HOLD.

Run `.venv/bin/python -B checks/check_strategy_watchlists.py` for a synthetic example.

### Signal confirmation and duplicate prevention

Enable confirmation before starting a strategy. The following example
requires two consecutive observations in the same direction.

```python
from breezex import StrategyEngine

engine = StrategyEngine(timeframe=5)
engine.create_strategy("trend", "NIFTY", exchange="INDEX")
engine.set_signal_rules("trend", indicators={"ema": [9, 21]},
                        entry=("EMA_9", ">", "EMA_21"),
                        exit=("EMA_9", "<", "EMA_21"))
engine.set_signal_confirmation("trend", observations=2, suppress_duplicates=True)
engine.start()
# Use an existing subscribed BreezeX client and poll throughout the session.
engine.run_signal_cycle(client, print)
print(engine.get_signal_confirmation("trend"))
```

- The filter applies to `run_signal_cycle()` and `run_signal_loop()`.
  Previews and watchlist scans show raw signals and leave progress unchanged.
  Use a condition that can stay true across observations. A crossover alone
  usually lasts one bar, so use `observations=1` for that event.
- Each distinct eligible closed candle or sampled tick counts once.
  Scheduled strategies count only due observations. A missing candle in
  unscheduled candle mode breaks the streak. Repeated polls do not count.
  A changed price at the same exchange timestamp can count as another tick.
- HOLD and CONFLICT reset the streak without calling the handler. After
  a confirmed BUY, another BUY is suppressed until a confirmed SELL or a
  new IST session. The same rule applies in reverse. Set
  `suppress_duplicates=False` to emit each matching observation from the
  threshold onward. Confirmed events include `confirmed` and `confirmation_count`.
- Pausing or stopping clears the streak and retains the last emitted direction.
  Changes to strategy definitions, rules or confirmation settings reset
  confirmation history. Claims happen before callbacks, even if a handler
  raises. Confirmation state is included in optional checkpoints.
- Stop the strategy before changing settings. Call
  `engine.clear_signal_confirmation("trend")` to restore default callbacks.

Run `.venv/bin/python -B checks/check_strategy_confirmation.py` to replay
eight synthetic candles and see the two confirmed signals.

### Automatic paper entries and exits

Use a BreezeX client in PAPER mode with a current instrument master and a
quote subscription for the exact trading symbol. The example uses two
consecutive completed candles for confirmation and buys two units.

```python
from breezex import StrategyEngine

engine = StrategyEngine(timeframe=1)
engine.create_strategy("trend", "RELIANCE", exchange="NSE")
engine.set_signal_rules("trend", indicators={"ema": [9, 21]},
                        entry=("EMA_9", ">", "EMA_21"),
                        exit=("EMA_9", "<", "EMA_21"))
engine.set_signal_confirmation("trend", observations=2)
engine.set_auto_execution("trend", client, quantity=2)
engine.start()

def report(event):
    print(event["signal"], event["execution"])
    return event["execution"]

results = engine.run_signal_cycle(client, report)
# For continuous polling use engine.run_signal_loop(client, report, poll_seconds=1)
```

- Execution is off by default. Bind an inactive strategy after configuring
  rules. All running bound strategies in one cycle must use the same
  client. Direct execution rejects index instruments. Use listed NSE
  equities or dated NFO contracts with valid quantities in units.
- BUY enters only from flat. SELL closes only the unchanged long position
  opened by that strategy. Pending orders and external position changes
  prevent execution. HOLD and CONFLICT skip orders. No shorts or scaling.
- The simulator uses an IOC limit and matching paper reference at the
  latest cached LTP, at most five seconds old or the configured age limit
  if shorter. Closed candles require a quote at or after candle close.
  Tick decisions require the same tick at execution. This simulation
  assumes liquidity at LTP and does not model spread or slippage.
- Orders pass through BreezeX paper validation and risk controls before
  the callback runs. Inspect `event["execution"]` for action, status,
  order ID and fill price or a skip/block reason. A callback exception
  cannot undo a fill. A blocked attempt can retry on a new eligible
  observation. Previews and watchlist scans never place orders.
- Inspect `engine.get_auto_execution("trend")` for the binding and tracked
  entry ID. Stopping retains the binding. Call `engine.stop("trend")` then
  `engine.clear_auto_execution("trend")` to disarm before changing the
  definition or unregistering. Neither operation closes positions.
  Clearing discards ownership, so manage any remaining position manually.
  Configure optional local exits before entry as shown below.

Run `.venv/bin/python -B checks/check_strategy_execution.py` for a fully
offline simulation with synthetic quotes and a temporary instrument master.

### Automatic stop-loss, target and trailing stop-loss

After binding PAPER execution with `set_auto_execution()` and before
calling `start()`, configure one or more price distances in rupees per unit.

```python
engine.set_auto_protection("trend", stoploss=5, target=15, trail_amount=4, step=2)
engine.start()
engine.run_signal_cycle(client, print)
print(engine.get_auto_protection("trend"))
```

- Levels use the actual simulated entry fill. At ₹101 the fixed stop is
  ₹96, target ₹116 and initial trailing stop ₹97. The higher stop applies.
  With a ₹2 step, a peak of ₹110 raises the trailing stop to ₹105. A decline
  never lowers it. Omit `step` to follow every observed increase.
- Each signal poll checks a fresh cached quote before the schedule,
  candle-close and confirmation filters. A threshold touch or crossing
  attempts one full exit at the observed LTP. A gap can fill beyond the
  threshold. No separate standing stop and target orders are created.
- A protective callback has `trigger="PROTECTION"` and a reason of
  `STOPLOSS`, `TARGET` or `TRAILING_STOPLOSS`. Inspect `event["protection"]`
  for levels and `event["execution"]` for the actual outcome. A blocked
  trigger remains active and retries on subsequent fresh polls, even
  after a price recovery. Resolve pending orders or changed positions
  before relying on another exit attempt.
- A completed exit clears the active levels and keeps the settings for
  the next entry. Use `clear_auto_protection("trend")` while inactive
  and flat to remove them.

**These are local PAPER checks.** Keep `run_signal_loop()` running or call
`run_signal_cycle()` repeatedly. Prices between polls can be missed.
Pausing, stopping, closing the process or losing fresh quotes interrupts
protection. No broker-side orders protect a position during an interruption.

Run `.venv/bin/python -B checks/check_strategy_protection.py` to replay a
trailing exit offline.

### Dynamic position sizing and capital allocation

Reserve PAPER capital under the registered strategy name. For a strategy
with signal rules and no existing execution binding, choose percentages
instead of a fixed quantity. This example uses a ₹100,000 local budget.

```python
client.allocate_capital("trend", 50000, total_capital=100000, mode="PAPER")
client.allocate_capital("other", 30000, mode="PAPER")
print(client.get_available_capital(mode="PAPER"))  # 20000

engine.set_auto_execution("trend", client, allocation_percent=50, risk_percent=1)
engine.set_auto_protection("trend", stoploss=5)
print(engine.preview_auto_quantity("trend", entry_price=101))
engine.start("trend")
engine.run_signal_cycle(client, print)
```

The strategy can use 50% of ₹50,000, or ₹25,000. At 1% planned risk
and ₹5 stop distance, the risk budget of ₹250 permits 50 units. At
₹101 per unit the planned purchase costs ₹5,050. Previewing is read-only.
Each new entry recalculates using the current reservation and fresh LTP.
Inspect `event["execution"]["sizing"]` for the entry plan when available.

- Use `allocation_percent` alone for a purchase-value cap. With only
  `risk_percent`, the allocation defaults to 100% of the reservation.
  Risk sizing requires a fixed or trailing stop. The tighter initial
  distance applies. Actual losses can exceed planned risk after a gap.
- Optional `cost_per_unit` adds an INR allowance to both purchase cost and
  risk per unit. It does not change simulated fills. Optional `max_quantity`
  caps units. All caps round down to complete listed lots, using full
  price times units even for derivatives. No leverage or margin estimate
  is assumed. If one lot cannot fit, the order is skipped.
- Use distinct reservation names across engines sharing a ledger. The
  ledger limits named allocations and does not track broker cash, P&L or
  spending by other clients. Missing reservations block new entries.
  Changing a reservation affects future entries only. Normal and protective
  exits retain the original filled quantity. Stopping, disarming or exiting
  leaves the reservation intact. Release it explicitly when finished with
  `client.allocate_capital("trend", 0, mode="PAPER")`.

Run `.venv/bin/python -B checks/check_strategy_sizing.py` to see a synthetic
50-unit entry and exit followed by a 25-unit entry after resizing.

### Re-entry, cooldowns and daily trade limits

Configure each registered strategy before starting it. With PAPER execution
bound, the following settings allow two filled entries per IST day,
including the first entry, and a two-minute wait after each exit.

```python
engine.set_reentry_rules(
    "trend", allow_reentry=True, cooldown_seconds=120, max_trades=2
)
engine.start("trend")
engine.run_signal_cycle(client, print)
print(engine.get_reentry_status("trend"))
```

- Only filled automatic entries count. Rejected orders, repeated observations,
  skipped signals and exits do not consume the strategy limit. The client's
  separate `set_trade_limits()` guard still applies.
- Set `allow_reentry=False` to prevent another entry that day, including
  after closing a position carried overnight. The daily count resets at
  midnight IST. Cooldowns use elapsed time from the actual exit fill and
  can cross midnight. Use whole seconds from 0 through 86400.
- Signal exits and protective exits remain available at the limit. A
  manual or portfolio square-off is detected on the next eligible signal
  poll while execution is bound. The engine skips that observation.
- A blocked BUY returns `execution["status"] == "SKIPPED"` with a reason
  of `COOLDOWN`, `MAX_TRADES` or `REENTRY_DISABLED`. No order is queued.
  A new eligible signal is needed after the wait. Check `trades_today`,
  `last_exit_at`, `cooldown_until` and `blocked_reason` in the status snapshot.
  These describe only the re-entry rules, independent of other checks.
- Each call replaces the settings. Stop before changing rules. Use
  `engine.clear_reentry_rules("trend")` to restore unlimited re-entry
  with no wait. Stopping, rebinding or clearing rules retains recorded
  fills. Unregistering removes this history. Checkpoints retain it across restarts.

Run `.venv/bin/python -B checks/check_strategy_reentry.py` to replay two
entries, two exits and both blocked attempts without a broker connection.

### Automated futures and options execution

Use an INDEX or NSE underlying for signals and a single listed NFO contract
for PAPER execution. BUY opens a long future, call or put. SELL closes that
position. For a long put, define the bearish entry as the BUY condition.

```python
from breezex import StrategyEngine

engine = StrategyEngine(timeframe=1)
engine.create_strategy("index_call", "NIFTY", exchange="INDEX")
engine.set_signal_rules("index_call", indicators={"ema": [9, 21]},
                        entry=("EMA_9", ">", "EMA_21"),
                        exit=("EMA_9", "<", "EMA_21"))
engine.set_fno_execution("index_call", client, product="CALL", expiry=0,
                         strike="ATM", lots=1)
engine.set_auto_protection("index_call", stoploss=5, target=10)

# With a connected PAPER client and a fresh instrument master
client.ws_subscribe("NIFTY")
# Once a fresh underlying tick has arrived
contract = engine.preview_fno_contract("index_call")
client.ws_subscribe(contract["symbol"])
engine.start()
engine.run_signal_cycle(client, print)
```

- Choose `product="FUT"` without a strike, or `"CALL"` / `"PUT"` with
  a listed strike or `"ATM"`, `"ITM"`, `"OTM"`. ATM selects the nearest
  listed strike for that side, preferring the lower strike on ties.
  `steps=2` moves two listed strikes from ATM for ITM or OTM.
  `expiry=0` selects the nearest active product expiry. Use a later
  zero-based index or an explicit listed ISO date to override it.
- Keep both the underlying and candidate contracts subscribed. ATM can
  change after preview. The engine does not manage subscriptions or
  fetch missing quotes. A missing or stale contract quote skips execution.
  For offline selection pass `spot_price=25000` to the preview method.
- The default is one lot. For dynamic sizing omit `lots` and supply
  `allocation_percent` or `risk_percent` with a named PAPER reservation.
  Use the contract price for `preview_auto_quantity(..., entry_price=...)`
  and the underlying price for its optional `spot_price` argument.
- Signals use underlying prices. Sizing, fills, stops and targets use
  the contract's own quote and listed lot size. Inspect
  `event["execution"]["contract"]` on order attempts or
  `engine.get_auto_execution("index_call")["active_contract"]` after entry.
  The filled contract stays pinned until exit. Protection can continue
  during a longer NFO session if the signal loop stays running.
- The next entry selects again. No automatic rollover, expiry settlement,
  or short selling is included in this single-leg method. Close positions before
  expiry. Use one execution binding per underlying per engine and client.

Run `.venv/bin/python -B checks/check_strategy_fno.py` for a synthetic
ATM change and an exit on the original contract without broker access.

### Multi-leg options automation

Use one underlying signal to open or close a same-expiry PAPER basket.
BUY opens all legs in their configured directions. SELL reverses the
filled quantities on the original contracts. This example trades a call
spread using a connected PAPER client with a current instrument master.

```python
from breezex import StrategyEngine

engine = StrategyEngine(timeframe=1)
engine.create_strategy("spread", "NIFTY", exchange="INDEX")
engine.set_signal_rules("spread", indicators={"ema": [9, 21]},
                        entry=("EMA_9", ">", "EMA_21"),
                        exit=("EMA_9", "<", "EMA_21"))
engine.set_multileg_execution("spread", client, expiry=0, legs={
    "lower": dict(instrument="CE", direction="LONG", strike="ATM", lots=1),
    "upper": dict(instrument="CE", direction="SHORT", strike="OTM", steps=1, lots=1),
})
engine.set_auto_protection("spread", stoploss=500, target=300)
client.ws_subscribe("NIFTY")
# After a fresh underlying tick arrives
legs = engine.preview_multileg_contracts("spread")
for leg in legs.values():
    client.ws_subscribe(leg["contract"]["symbol"])
engine.start()
engine.run_signal_cycle(client, print)
```

- Supply at least two uniquely named legs. Choose CE or PE, LONG or
  SHORT, a fixed strike or ATM/ITM/OTM, and a positive lot count per leg.
  All legs share an expiry date or zero-based expiry index. The preview
  accepts `spot_price` for offline selection and returns signed units.
  Keep candidate contracts subscribed as ATM changes. The engine pins
  the actual filled contracts until exit.
- The paper simulator stages all fills together. Missing or stale quotes,
  duplicate contracts, pending orders, changed positions and failed
  validation block the basket. Check `event["execution"]["status"]` and
  `reason` for failures. Successful reports include per-leg order IDs,
  quantities, sides and fill prices in `legs`. Inspect
  `engine.get_auto_execution("spread")["active_legs"]` for open legs.
- **Basket protection uses gross INR across all legs.** Stop-loss,
  target, trailing amount and step refer to combined P&L from entry.
  For example, a ₹10 gain on 65 long units and a ₹5 loss on 65 short
  units give ₹325 gross P&L. A ₹300 target exits the entire basket
  on that poll. Protection requires ongoing polling and fresh leg quotes.
- One filled basket entry counts as one strategy trade. Client-wide order
  and position limits apply per leg. If a manual change leaves only some
  legs open, automatic exits are blocked. Reconcile the remaining positions
  manually before continuing.
- This PAPER model assumes full fills at cached LTPs. It does not model
  short-option margin, fees, slippage, real-world partial fills, rollover
  or expiry settlement. Use fixed lots and close positions before expiry.

Run `.venv/bin/python -B checks/check_strategy_multileg.py` to replay the
spread and its combined target exit without connecting to the broker.

### Simultaneous multi-strategy execution

Use one subscribed client to evaluate running strategies concurrently.
The example assumes fresh quotes and sufficient candle history for both
symbols. Without an execution binding it only reports signals.

```python
from breezex import StrategyEngine

engine = StrategyEngine(timeframe=1)
for name, symbol, period in [("fast", "RELIANCE", 5), ("slow", "SBIN", 20)]:
    engine.create_strategy(name, symbol, exchange="NSE")
    engine.set_signal_rules(name, indicators={"sma": [period]},
                            entry=("close", ">", f"SMA_{period}"),
                            exit=("close", "<", f"SMA_{period}"))
engine.start()

def report(event):
    return event["signal"], event.get("execution")

results = engine.run_multi_strategy_cycle(client, report, workers=2)
print(results)
# For continuous operation, use the blocking loop instead of a single cycle.
# engine.run_multi_strategy_loop(client, report, workers=2, poll_seconds=1)
```

- The cycle returns a dictionary in registration order. Each eligible
  registration reports `DISPATCHED` with the callback result, `SKIPPED`
  for no new eligible event, or `ERROR` with exception details.
  A dispatched callback can still report a blocked order. Inspect
  `event["execution"]` for the paper outcome when execution is enabled.
- The loop polls available strategies without waiting for every callback.
  It keeps at most one outstanding task per strategy. A busy strategy
  misses polls, including local protective checks. Keep handlers short
  and thread-safe. Shared worker capacity is limited by `workers` (default 4).
- Call `engine.get_multi_strategy_status()` for running state, per-strategy
  counters, busy flags and the most recent error. Call `engine.stop_scheduler()`
  from a callback or another thread to skip pending work and wait for active
  handlers to finish before the loop returns its final status. Strategies
  retain their lifecycle state. Only one runner may use an engine at a time.
- Exceptions from one strategy leave other strategies running. A failed
  callback does not reverse fills or replay the claimed event. All armed
  strategies must share the supplied client. Order checks and fills
  are serialized. When strategies compete for a shared limit, the first to
  reach the check may win regardless of registration order. Use the
  sequential `run_signal_cycle()` if registration order must determine priority.

Run `.venv/bin/python -B checks/check_strategy_parallel.py` for an offline
example that verifies two callbacks overlap.

### Portfolio and strategy risk limits

Bind PAPER execution before setting a strategy limit. The portfolio
guard observes the entire supplied PAPER client. The strategy guard
tracks positions opened by that registration, including their manual
reductions and exits. The tighter applicable constraint governs an entry.

```python
# Example limits in INR for an already configured strategy
engine.set_portfolio_risk(client, max_loss=3000, max_drawdown=2000,
                          max_exposure=200000, max_positions=5)
engine.set_strategy_risk("trend", max_loss=750, max_profit=1500,
                         max_exposure=50000, exit_on_breach=True)
print(engine.get_risk_status())         # portfolio
print(engine.get_risk_status("trend"))  # one strategy
```

| Setting | Behaviour |
| --- | --- |
| `max_loss` | Block entries when observed daily gross P&L reaches the negative limit. |
| `max_profit` | Block entries when observed daily gross P&L reaches the profit target. |
| `max_drawdown` | Block entries after a fall from the highest observed daily P&L, starting at zero. |
| `max_exposure` | Check gross marked value plus the proposed entry, summing absolute units times price for each leg. |
| `max_positions` | Count open instruments including each proposed basket leg. |
| `exit_on_breach` | Optionally attempt exits on a daily loss, profit or drawdown breach. Defaults to false. |

- P&L combines realized and unrealized amounts before fees. Each eligible
  signal poll and status query can latch a daily breach. Recovery does
  not unlock entries. The lock resets on the next IST date. Daily P&L
  checks require a flat start to the day and fresh cached marks (up to
  five seconds old). Missing required data blocks entries. Inspect
  `unavailable`, `breach` and `blocked_reason` for details.
- Exposure and position limits apply to proposed entries and never force
  a sale by themselves. Exposure uses contract value or option premium,
  without margin offsets or a model of short-option loss. These controls
  only gate this engine's automated PAPER entries. Existing client-wide
  guards still apply. Manual orders and other engines are independent.
- When enabled, risk exits run before schedules and signal confirmation.
  A portfolio breach applies to each running bound strategy on its next
  eligible poll. Check `event["trigger"] == "RISK"` and the execution
  status. A blocked exit can retry while the breach is active. Manually
  opened, externally changed, paused or stopped positions require manual
  attention. Keep polling and maintain fresh subscriptions. Exits are
  neither instantaneous nor guaranteed.
- Each setter replaces that scope's limits. Use `engine.clear_risk_limits()`
  for the portfolio or `engine.clear_risk_limits("trend")` for a strategy.
  A latched daily breach cannot be cleared that day. Settings, observed
  peaks and locks survive restarts when checkpoints are enabled.

Run `.venv/bin/python -B checks/check_strategy_risk.py` for an offline
loss-triggered PAPER exit followed by a blocked re-entry.

### PAPER and LIVE automation modes

**LIVE automation can send real orders.** Registration, previews and
configuration alone never submit orders. Start with PAPER and a separate
test client. Read the [ICICI Direct Breeze API requirements](https://api.icicidirect.com/breezeapi/documents/index.html)
for registered static IP, API key and rate limits before using LIVE.

```python
# Default binding for a registered, inactive strategy with signal rules
engine.set_auto_execution("trend", paper_client, quantity=2)
print(engine.get_auto_execution("trend"))
```

To use LIVE, first reconcile any existing positions and stop the strategy.
Clear the previous execution binding. Use a dedicated authenticated client
with the exact trading symbol subscribed and a fresh instrument master.
The following example arms one strategy. It does not start the engine.

```python
live_client.set_trading_mode("LIVE", confirm_live=True)
engine.set_auto_execution("trend", live_client, quantity=2,
                          mode="LIVE", confirm_live=True)
print(engine.get_auto_execution("trend"))
```

- Only arm a strategy whose rules you intend to execute. Starting it and
  calling a signal cycle or loop, including a concurrent runner, enables
  real orders without a further prompt. The engine never switches the
  client mode for you. Session renewal or changing client mode invalidates
  the binding, even if the client later returns to LIVE.
- LIVE supports long-only, fixed-unit NSE equities and exact dated NFO
  contracts. Use a valid lot multiple and the actual index expiry where
  applicable. Dynamic sizing, underlying-to-contract selection, baskets
  and engine-level PAPER risk limits remain PAPER-only. Configure client
  guards separately for LIVE. Signal confirmation, re-entry limits and
  local stop, target and trailing checks are available.
- The engine uses IOC limits at fresh cached LTPs and checks pending orders
  and signed positions. Avoid manual trades or another bot on the same
  stock code. Unrelated activity can prevent an exit. A quote can move
  before the broker processes the request. Fills are never guaranteed.
- A `SUBMITTED` event acknowledges a broker ID. On subsequent signal polls
  the engine reads order details, net position and reported trades before
  updating held quantity. No new order is sent while pending. Terminal
  updates use `trigger="ORDER_UPDATE"` and include `filled_quantity` and
  the weighted fill price when executed. A terminal partial entry counts
  once. Partial exits retain the remaining units. Cooldowns and trade
  counts use the IST time the engine verifies the fill.
- Use `engine.refresh_live_execution("trend")` for a read-only pending
  check even while stopped. Inspect `engine.get_auto_execution("trend")`
  for held units and pending IDs. An unknown submission outcome halts
  further writes. Check the broker order book, trade book and positions
  before taking further action. Never blindly retry a submission.
- Stopping a loop or strategy does not cancel orders or close positions.
  Protection runs locally only while polling with fresh data and verified
  fills. Broker calls can delay other strategies. LIVE recovery always disarms execution.
  Reconcile directly with the broker after an interruption. When inactive,
  `engine.clear_auto_execution("trend")` detaches a flat binding. If local
  state still shows exposure or uncertainty, pass `reconciled=True` only
  after independently resolving it. Detaching leaves the client mode
  unchanged. Select PAPER explicitly before rebinding for simulation.

Run `.venv/bin/python -B checks/check_strategy_modes.py` for a fully
offline example. The check uses synthetic credentials, blocked network
sockets and simulated broker responses. It does not test a real account.

### Strategy state persistence and crash recovery

Persistence is opt-in. Give an engine a new local SQLite path once.
It automatically checkpoints strategy changes, order outcomes and event
claims before calling handlers. The engine returns the committed revision
from `save_state()`. Keep the file private. It contains strategy rules,
order references and portfolio data.

```python
from pathlib import Path
from breezex import StrategyEngine

path = Path("strategies.sqlite")
if path.exists():
    # Supply a fresh, empty PAPER client if the snapshot includes a PAPER book.
    engine = StrategyEngine.restore_state(path, client=paper_client)
    print(engine.get_recovery_status())
    print(engine.list_strategies())
else:
    engine = StrategyEngine(timeframe=1)
    engine.save_state(path)
    engine.create_strategy("trend", "RELIANCE", exchange="NSE")
    engine.set_signal_rules("trend", entry=("close", ">", 100), exit=("close", "<", 100))
    engine.set_auto_execution("trend", paper_client, quantity=2)
    engine.set_auto_protection("trend", stoploss=5)
```

**PAPER recovery.** Review the restored positions and settings, reconnect
feeds, restore subscriptions and allow candle history to warm up. Start
each strategy explicitly when ready. All recovered registrations are
stopped except disabled strategies, which stay disabled. Strategy-only
checkpoints can be restored without a client.

- The snapshot includes configuration, rules, schedules, watchlists,
  tick and candle claims, confirmation streaks, re-entry history, risk
  locks and peaks, selected contracts, protective levels and the PAPER
  book. A previously claimed observation stays consumed even if its
  callback failed or the process exited before the callback finished.
- Use one dedicated PAPER client per checkpoint. If using a separate
  `capital_db`, retain that database at its original path. The checkpoint
  includes in-memory PAPER capital and client limits. Call
  `engine.save_state()` after changes made directly on the client, including
  manual PAPER orders, to flush them before the next engine checkpoint.
- Credentials, connections, quote and candle caches, callbacks, custom
  indicator functions, worker threads and square-off timers are excluded.
  Re-register custom indicators and callbacks and review timed exits
  before restarting. No local protection runs during downtime.

**LIVE recovery.** The engine records order intent before sending a LIVE
write. A crash can leave an intent without an acknowledgement even if the
broker received the order. Recovery never replays the request. Use
`engine.get_recovery_status()["live"]` to inspect saved symbols, known
holdings, order IDs and interrupted requests. A local snapshot cannot
establish the current broker position.

1. Reconcile open orders, fills and positions directly with the broker.
   Resolve any remaining exposure or pending orders independently.
2. Only after reconciliation, call
   `engine.acknowledge_live_recovery("trend", reconciled=True)` for each
   affected registration. This clears the local hold and leaves execution
   disarmed. Review trade counts and cooldowns for fills during downtime.
3. Reconfigure execution and protection explicitly before starting.
   No LIVE binding, automatic broker login or unattended restart is restored.

**Storage behaviour.** Use one active engine per file. Restoring takes
ownership of the next revision. An older writer cannot overwrite it.
SQLite transactions preserve the last committed state after an interrupted
write. Corrupt or unsupported checkpoints raise a validation error. On
a failed save, stop the old runner, correct the storage problem and restore
the last committed checkpoint. Avoid deleting the database to bypass
a recovery hold. The file is unencrypted and should be kept on trusted
local storage. Full snapshots grow with the PAPER order history.

Run `.venv/bin/python -B checks/check_strategy_recovery.py` for an offline
recovery demonstration with a restored trailing stop.

### Reconnect and reconcile LIVE strategies

Enable reconnect when first opening the feed. Keep the signal loop running.
This example assumes an authenticated client and an existing LIVE strategy named
`trend` for RELIANCE.

```python
client.ws_connect(auto_reconnect=True, max_retries=5, retry_delay=1)
client.ws_subscribe("RELIANCE")
print(bot.get_reconciliation_status("trend"))  # None before the first check
print(bot.reconcile_strategy("trend"))         # immediate broker check
```

A dropped market feed or subscribed LIVE order feed blocks new strategy orders.
The next signal poll after socket replacement checks the known order ID, fills,
open orders and net quantity. A confirmed missed fill produces one `ORDER_UPDATE`
during automatic reconciliation. A manual check applies confirmed fills directly.
After `MATCHED`, signal evaluation can continue on the next poll. Local protective
exits cannot execute during an outage or while waiting for fresh quotes.

- `DISCONNECTED` waits for the feed. After retry exhaustion or a deliberate
  disconnect, reconnect and restore subscriptions manually.
- `PENDING` and `UNAVAILABLE` retry on signal polls at least two seconds apart.
- `CONFLICT` blocks execution. Compare the broker order book, trades and position
  with the strategy, resolve discrepancies and call `reconcile_strategy` again.
  Same-stock trade comparisons include other expiries and use the daily tradebook.
- `UNKNOWN` requires manual broker investigation. BreezeX never retries an
  uncertain submission or adopts an unidentified order.

For a restored LIVE strategy use `bot.reconcile_strategy("trend", client=client)`
with the original broker account and instrument master. This reads LIVE data even
with a PAPER client. The result leaves the saved recovery hold intact. Review any
exposure and follow the recovery procedure above before explicitly rearming.
The last check is a snapshot and does not continuously monitor account changes.

Run `python3 checks/check_strategy_reconciliation.py` offline from the BreezeX
directory to simulate a missed fill followed by a position conflict.

### Strategy logs and execution journal

Every engine keeps the latest 1,000 events across all strategies in memory.
The execution journal filters that shared history. With `save_state()` enabled,
SQLite checkpoints include the retained rows and `restore_state()` continues
their sequence numbers. Older checkpoints start with empty history.

```python
# Use the engine that ran your strategy.
recent = bot.get_strategy_logs("trend", limit=20)
errors = bot.get_strategy_logs(event="ERROR")
orders = bot.get_execution_journal("trend")
fills = bot.get_execution_journal("trend", status="FILLED")
count = bot.export_execution_journal("trend-orders.jsonl", "trend")
```

Filters ignore case. Results are independent copies in chronological order.
The limit selects the latest matching rows. Event types include `LIFECYCLE`,
`BINDING`, `SIGNAL`, `EXECUTION`, `RECONCILIATION` and `ERROR`. An execution
row includes the signal and trigger when available, plus the action, status
and available order details. Multi-leg fills keep their per-leg details.
Suppressed confirmations appear as signals. Repeated polls of the same
claimed observation do not create new decisions.

A LIVE submission and its subsequent updates share an order ID. Count confirmed
fills using filled quantities, including partial fills. Skipped and blocked
decisions also appear in the journal. Use broker records for account-wide history.

Export creates a new JSON Lines file and refuses to overwrite an existing path.
Times and decimal prices are strings in the export. Protect these files as
trading records. The optional `configure_logging()` diagnostics include sequence,
event, mode and status. Callback exceptions record their type without the message.

Run `python3 checks/check_strategy_journal.py` from the BreezeX directory for
an offline PAPER example that checks a temporary export.

### Strategy alerts and notifications

Subscribe before starting the strategy. A synchronous Python callback receives
an independent copy of each matching new journal row on a background thread.
This example prints fills and blocked or rejected orders locally.

```python
def notify(row):
    print(row["timestamp"], row["name"], row["mode"], row["status"],
          row.get("action"), row.get("order_id"), row.get("reason"))

token = bot.subscribe_strategy_alerts(
    notify, name="trend", events="EXECUTION",
    statuses=["FILLED", "BLOCKED", "REJECTED", "UNKNOWN"],
)

# Run your strategy here. After the last cycle, drain and detach the handler.
if not bot.flush_strategy_alerts(token, timeout=5):
    print("Alerts still pending")
print(bot.get_strategy_alert_status(token))
bot.unsubscribe_strategy_alerts(token)
```

Omit filters to receive every new journal event. Each of `name`, `events`,
`statuses`, `mode` and `triggers` accepts a string or collection. Matching is
case-insensitive. All supplied filters must match. For example, use
`events=["RECONCILIATION", "ERROR"]` for connection checks and dispatch errors,
or `triggers=["RISK", "PROTECTION"]` for protective decisions. LIVE order
updates use `ORDER_UPDATE`. A submission and a fill are separate events.

Each subscription has an independent queue of 256 waiting alerts by default.
Set `queue_size` between 1 and 10,000. If full, it drops the oldest waiting row.
Check `dropped`, `callback_errors`, `delivered`, `queued` and `in_flight` with
`get_strategy_alert_status(token)`. A failed callback is counted once and
delivery continues without retry. Unsubscribing discards queued rows and lets
an in-flight callback finish.

Delivery is best effort within the current process. Alerts can arrive before
the corresponding checkpoint finishes. Subscribe again after restoring an
engine. Existing journal rows are never replayed. No external messaging service
is configured. Use a handler with bounded timeouts for external notifications.

Run `python3 checks/check_strategy_alerts.py` from the BreezeX directory to
simulate a PAPER entry and protective exit offline.

### Strategy monitoring dashboard and runtime statistics

Read the current engine from a monitoring thread or a strategy callback.
These methods use local state and make no broker requests.

```python
dashboard = bot.get_strategy_dashboard()
print(dashboard["summary"])
print(dashboard["strategies"]["trend"])
print(bot.get_strategy_runtime("trend"))
report = bot.export_strategy_dashboard("strategy-dashboard.html")
print(report.resolve())
```

Call the snapshot methods again to refresh. The standalone HTML export is
static, contains strategy details and requires a new file path each time.
The dashboard shows lifecycle and execution state, the last observed risk
breach and reconciliation result, and delivery counters for active alerts.
Local position labels reflect strategy ownership and may differ from broker
holdings. A recovery hold appears as `RECOVERY` even though LIVE is disarmed.

- Each dispatch attempt counts as one poll. A completed poll either dispatched
  a callback, skipped it or raised an error. A busy poll is still in progress.
- Durations include strategy evaluation, execution and callback time. The
  monitor uses a monotonic timer for milliseconds and wall-clock IST timestamps.
- Fills count execution reports with confirmed fills, including partial fills.
  One basket report counts once. A callback error can accompany a fill.
  A skipped order decision can still produce a dispatched callback.
- Counters span pause, stop and restart within one registration. Unregistering
  or restoring an engine resets runtime statistics. Saved journal history is
  independent of these counters.

Run `python3 checks/check_strategy_dashboard.py` from the BreezeX directory.
It prints a temporary HTML path after simulating a PAPER entry and stop-loss exit.

### Phase 10 validation

Run `python3 checks/check_phase10.py` from the BreezeX directory with the
editable installation to exercise all 25 offline strategy demos. See the
[Phase 10 validation guide](docs/VALIDATION_PHASE10.md) for regression
commands, integration scenarios and the limits of simulated broker testing.

## Backtesting guide

See [Phase 9 validation](docs/VALIDATION_PHASE9.md) for test coverage and limitations.
The 0.9.0 release predates backtesting.

Run the offline checks from the BreezeX directory with the project environment.

```bash
.venv/bin/python -B checks/check_phase9.py
.venv/bin/python -B -m unittest discover -s tests -t . -q
```

```python
from breezex import BacktestEngine

bt = BacktestEngine(initial_capital=100000, mode="INTRADAY",
                    brokerage=20, slippage=0.05)
print(bt.get_backtest_config())
bt.configure_backtest(initial_capital=75000, mode="POSITIONAL")
print(bt.cash)  # 75000
bt.reset_backtest()  # Keep current settings and reset simulated cash
bt.reset_backtest(restore_initial=True)  # Restore constructor settings
print(bt.cash)  # 100000
```

| Setting | Default | Meaning |
| --- | --- | --- |
| `initial_capital` | 100000 | Positive starting cash in INR |
| `mode` | INTRADAY | INTRADAY, POSITIONAL or SWING, case-insensitive |
| `brokerage` | 0 | Nonnegative INR per executed order |
| `slippage` | 0 | Percentage from 0 inclusive to 100 exclusive. 0.05 means 0.05% |

`BacktestConfig` is an immutable settings record. Numeric settings and
`bt.cash` use Decimal. Both configuration methods return independent dictionaries.
An invalid update raises `ValidationError` without changing any settings.
A changed configuration or reset restores starting cash and clears cached
indicator results. Custom indicator registrations and cache limits survive.

The engine inherits the Phase 8 indicator and signal methods. It has no
broker order interface. [Simulated order execution](#simulated-order-execution)
is optional. Each replay has its own [capital ledger](#backtest-position-sizing-and-capital).

```bash
.venv/bin/python -B checks/check_backtest_config.py
.venv/bin/python -B -m unittest tests.test_backtest_config
```

### Historical data for backtesting

Prepare one instrument and timeframe per load. This example runs offline.

```python
import pandas as pd
from breezex import BacktestEngine

bt = BacktestEngine()
raw = pd.DataFrame({
    "timestamp": pd.date_range("2026-01-05 09:15", periods=6, freq="5min"),
    "open": 100, "high": 110, "low": 99,
    "close": [100, 102, 104, 106, 108, 110], "volume": 100,
})
print(bt.validate_backtest_data(raw, timeframe=5))
bars = bt.prepare_backtest_data(raw, timeframe=5, warmup_bars=2)
bars["SMA_3"] = bt.sma(bars, 3)
print(bars.loc[~bars.is_warmup, ["candle_end", "close", "SMA_3"]])
```

- For a local UTF-8 CSV, use `bt.load_csv("prices.csv", timeframe=5, warmup_bars=2)`.
  Provide ISO candle opens under timestamp, datetime or date, plus open,
  high, low and close. A DataFrame can instead use a DatetimeIndex.
  Volume and open_interest are optional. Column names are case-insensitive.
  Times are converted to naive IST. Daily bars use midnight labels.
- Specify 1–375 minutes or `"DAY"`. The default is one minute. Use
  `exchange="NFO"` for derivatives and `index_expiry` for index contracts.
  Validation checks the session grid, including shortened final bars.
  NSE holiday coverage is 2026–2027. The report lists other years under
  `weekday_only_years` because only weekdays can be checked there.
- Validation returns a report without loading data. Malformed prices,
  off-grid timestamps and unclosed or partial candles raise `ValidationError`.
  Sequence checks count duplicate timestamps and missing slots between
  the first and last supplied candles. Preparation sorts the input and
  rejects duplicates. Use `strict=False` to keep gaps without filling them.
  Inspect the original sequence report via `bars.attrs["validation"]`.
- Successful loads reset simulated cash and cached indicators and replace
  `bt.backtest_data`. That property returns a copy. Resetting the engine
  preserves the loaded candles. A failed load preserves the previous dataset.
- Include sufficient earlier candles in your input. Warm-up marks the
  first N rows without fetching extra history. Calculate indicators before
  filtering those rows out of strategy decisions. Use `candle_end` for timing.

For a broker history request, pass an already configured BreezeX client.
The adapter requests completed candles with quality metadata and reuses
the client's history cache by default. Set `refresh_cache=True` to refresh
or `use_cache=False` to bypass it. Broker history requires credentials.

```python
bars = bt.load_historical_data(
    symbol="NIFTY", exchange="INDEX", timeframe=5,
    from_date="2026-01-05", to_date="2026-01-09",
    client=client, warmup_bars=20,
)
```

```bash
.venv/bin/python -B checks/check_backtest_data.py
.venv/bin/python -B -m unittest tests.test_backtest_data
```

### Backtest strategy definition and execution

`run_backtest()` evaluates the active strategy against the loaded candles and
returns a new DataFrame with indicator columns and a nullable `SIGNAL` column.
Signals are available at `candle_end`. Warm-up candles contribute to indicators
and have missing signals. The default run is signal-only. A SELL condition
can match even when there is no open position.

**EMA crossover preset** (defaults of 9 and 21 bars)

```python
import pandas as pd
from breezex import BacktestEngine

bt = BacktestEngine(initial_capital=100000)
bars = pd.DataFrame({
    "timestamp": pd.date_range("2026-01-05 09:15", periods=9, freq="min"),
    "open": 3, "high": 6, "low": 1, "close": [4, 3, 2, 1, 2, 3, 4, 3, 2],
})
bt.prepare_backtest_data(bars, timeframe=1, warmup_bars=3)
bt.register_strategy("EMA_CROSSOVER", fast_ema=2, slow_ema=3)
result = bt.run_backtest()
print(result[["candle_end", "close", "EMA_2", "EMA_3", "SIGNAL"]].to_string(index=False))
```

**Declarative rules** using the same engine and candles

```python
bt.register_strategy("filtered", indicators={"ema": [2, 3]})
bt.set_entry_conditions([
    ("EMA_2", "crossover", "EMA_3"),
    ("close", ">", 2),
])
bt.set_exit_conditions(("EMA_2", "crossunder", "EMA_3"))
signals = bt.run_backtest()
```

Lists default to AND. Use `logic="OR"` or nest [strategy signals](#strategy-signals)
groups. A matching entry gives BUY, an exit gives SELL, both give CONFLICT
and neither gives HOLD. Missing decisions remain missing. Clear one side with
`None`. A strategy can also start directly with the condition setters.

**Custom Python strategy** using a configurable threshold

```python
def decide(history, threshold):
    close = history["close"].iloc[-1]
    return "BUY" if close > threshold else "HOLD"

bt.register_strategy("threshold", decide, threshold=3)
signals = bt.run_backtest()
```

Registering a strategy replaces the previous definition. Resetting or loading
candles retains it. Use either a callback or condition setters. A callback
receives a copy of all bars through the current decision, including warm-up
history, plus its registered keyword arguments. It can return BUY, SELL,
HOLD, CONFLICT, None or pd.NA. Use trusted callbacks and causal input
columns only. External state and precomputed columns can leak later data.
For long histories prefer vectorized rules because copying each growing
prefix is more expensive. The optional `indicators` mapping accepts built-ins.
Calculate custom indicators inside the callback using the supplied history.

```bash
.venv/bin/python -B checks/check_backtest_strategy.py
.venv/bin/python -B -m unittest tests.test_backtest_strategy
```

### Historical candle replay

`bt.replay_candles()` creates an independent snapshot of the prepared data
and active strategy. You can also replay raw candles without registering a
strategy. The clock advances to each observed candle end in naive IST.

```python
import pandas as pd
from breezex import BacktestEngine

bt = BacktestEngine()
bars = pd.DataFrame({
    "timestamp": pd.date_range("2026-01-05 09:15", periods=9, freq="min"),
    "open": 3, "high": 6, "low": 1, "close": [4, 3, 2, 1, 2, 3, 4, 3, 2],
})
bt.prepare_backtest_data(bars, warmup_bars=3)
bt.register_strategy("EMA_CROSSOVER", fast_ema=2, slow_ema=3)
replay = bt.replay_candles()
for candle in replay:
    if candle.is_warmup:
        continue
    print(replay.current_time, candle.close, candle.SIGNAL)
    if candle.SIGNAL == "BUY":
        replay.pause()

print(replay.status, replay.previous_candle.close)
for candle in replay.resume():
    print(replay.current_time, candle.close, candle.SIGNAL)
```

The example pauses at the 09:21 BUY and resumes with the 09:22 candle.
For a strategy that may still be warming up, guard comparisons with
`pd.notna(candle.SIGNAL)`. Raw candles have no generated SIGNAL column.

| Control or property | Behavior |
| --- | --- |
| `step()` | Advance once without waiting, even while paused. Returns None at the end. |
| `pause()`, `resume()` | End the current loop and allow a new loop to continue on the next candle. |
| `reset()` | Rewind this snapshot. Replay will call custom strategies again. |
| `status` | READY, RUNNING, PAUSED or FINISHED. |
| `current_time`, `session_date` | Candle close time and date, initially None. |
| `current_candle`, `previous_candle` | Copies of the latest and preceding observed rows. Return None until available. |
| `history()` | Copy of the visible prefix including warm-up rows. |
| `new_session`, `session_closed` | First observed candle of a date and scheduled exchange close respectively. |

Use `bt.replay_candles(speed=5)` or `replay.set_speed(5)` to pace synchronous
iteration at five candles per second plus processing time. Zero is unpaced.
The clock skips missing intervals and overnight gaps. Previous candles can
belong to the prior session. An input file can finish before the market closes.

Built-in indicators and rules are computed in advance. Replay reveals them
one row at a time. Custom strategy callbacks run only when advancing past
warm-up, with history through that close. A failed callback leaves the
cursor at the last successful candle. External callback state is not reset.
Keep callbacks independent of future data, including the engine's full
`backtest_data` property. Create a new replay to pick up changes to data or
strategy. Automatic order simulation is opt-in.

```bash
.venv/bin/python -B checks/check_backtest_replay.py
.venv/bin/python -B -m unittest tests.test_backtest_replay
```

### Simulated order execution

Manual orders belong to one replay and use its loaded instrument. This
offline example buys two units at the next open of 102. A sell stop later
fills at 103 for gross realized P&L of INR 2.

```python
import pandas as pd
from breezex import BacktestEngine

bt = BacktestEngine()
bars = pd.DataFrame({
    "timestamp": pd.date_range("2026-01-05 09:15", periods=4, freq="min"),
    "open": [100, 102, 110, 105], "high": [105, 106, 112, 108],
    "low": [98, 100, 107, 101], "close": [104, 105, 108, 103],
})
bt.prepare_backtest_data(bars)
replay = bt.replay_candles()
replay.step()
entry = replay.place_order("BUY", 2)
replay.step()
stop = replay.place_order("SELL", 2, "STOP_MARKET", trigger_price=103)
replay.step()
replay.step()
print(replay.get_position())
```

Submit after a non-warm-up close. An order can first fill on the next
observed candle. The returned ID is local to the replay.

- `place_order("BUY", 2, "LIMIT", price=101)` places a limit order.
  `STOP_MARKET` requires a trigger_price. `STOP_LIMIT` also requires price.
  `STOPLOSS` selects stop-market without a price and stop-limit with one.
- `modify_order(order_id, quantity=3, price=100)` changes a pending manual
  limit order. Use `trigger_price` to modify a stop before activation.
  `cancel_order(order_id)` cancels a pending manual order.
- Inspect `get_order_status(id)`, `get_order_details(id)` and
  `get_execution_price(id)`. Unfilled prices are None. Status is OPEN,
  FILLED, CANCELLED or EXPIRED. Activated stop limits expose `triggered=True`.
  `get_orderbook()` and `get_tradebook()` return lists of dictionaries.
  `get_position()` reports signed quantity, average price and gross realized
  P&L including reductions and reversals. Replay reset clears the ledger.

**Automatic strategy execution** using the same four candles

```python
bt.set_entry_conditions(("close", "==", 104))
bt.set_exit_conditions(("close", ">=", 108))
result = bt.run_backtest(execute_orders=True, quantity=2)
print(result[["candle_end", "SIGNAL", "POSITION_QTY", "AVG_PRICE", "REALIZED_PNL"]])
print(result.attrs["orders"])
print(result.attrs["trades"])
```

Use `bt.replay_candles(execute_orders=True, quantity=2)` for stepwise
automatic execution. The default long model queues market buys when flat and
sells the entire long position on SELL. It ignores repeated entries,
conflicts and missing signals. Manual orders are disabled in automatic mode.
Manual simulation also supports shorts. The two modes have independent ledgers.

**Fill assumptions**

- Market orders use the next open. A limit gets a better opening price when
  available, otherwise the limit on a touch. Set `limit_fill="THROUGH"`
  on replay to require a strictly better price before filling a limit.
- Stops trigger on a touch. A stop-market gap fills at the open. Stop limits
  remain active if the opening gap violates their limit. An intrabar trigger
  assumes continuous movement to that price. A strict equal-price stop limit
  waits for a later candle when the intrabar sequence is unknown.
- All fills are full quantity. Opening fills precede intrabar fills, with
  submission order within each phase. Intrabar `filled_at` records the
  observing candle end since OHLC cannot establish the exact time.
- Manual validity defaults to DAY. DAY orders expire at session close or
  before the next session if the close was missing. Use `validity="GTC"`
  to carry orders across sessions. Automatic INTRADAY uses DAY and skips
  closing-bar submissions. POSITIONAL and SWING use GTC, including for daily data.
  A truncated file can leave orders OPEN. See [session exits](#intraday-and-positional-backtesting).
- Simulated fills enforce available margin and [configured costs](#backtest-charges-and-slippage).
  Liquidity and partial fills are not modeled.

```bash
.venv/bin/python -B checks/check_backtest_execution.py
.venv/bin/python -B -m unittest tests.test_backtest_execution
```

### Simulated stop-loss, target and trailing exits

Configure the engine before creating a replay or running with
`execute_orders=True`. The rules also apply to manual long and short
positions in new replays. Existing replays keep their original settings.

```python
import pandas as pd
from breezex import BacktestEngine

bt = BacktestEngine()
bars = pd.DataFrame({
    "timestamp": pd.date_range("2026-01-05 09:15", periods=4, freq="min"),
    "open": [99, 100, 106, 107], "high": [100, 104, 112, 109],
    "low": [98, 97, 101, 104], "close": [99, 103, 110, 105],
})
bt.prepare_backtest_data(bars)
bt.set_entry_conditions(("close", "==", 99))
bt.set_stoploss(points=5)
bt.set_target(risk_reward=3)
bt.set_trailing_stoploss(points=6)
bt.set_breakeven(points=4)
result = bt.run_backtest(execute_orders=True, quantity=2)
print(result[["candle_end", "POSITION_QTY", "STOPLOSS", "TARGET",
              "EXIT_REASON", "REALIZED_PNL"]].to_string(index=False))
```

The simulated entry fills at 100. The initial stop is 95 and the target
is 115. The stop advances to 100 and then 106 on successive closes. The
next candle hits 106, giving gross realized P&L of INR 12 for two units.

| Method | Choose one distance per call |
| --- | --- |
| `set_stoploss()` | `points=5`, `percent=2` or `atr_multiplier=2, atr_period=14` |
| `set_target()` | `points=10`, `percent=4` or `risk_reward=2` |
| `set_trailing_stoploss()` | `points=5` or `percent=2` |
| `set_breakeven()` | `points=4` or `percent=1` of favorable movement |
| `set_exit_policy()` | `same_bar="STOP_FIRST"` (default) or `same_bar="TARGET_FIRST"` |
| `clear_exit_rules()` | Remove all protective settings and restore stop-first ordering. |

**Timing and price assumptions**

- Percentages use percentage points. Entry-based rules use the actual
  average fill. Risk-reward targets require a configured stop-loss and
  use its initial distance, independent of later stop changes. ATR uses
  the previous completed candle and stays fixed for that entry. If ATR
  is missing or zero, or a required price is invalid, the opening order
  is REJECTED. Include enough warm-up candles before the first entry.
- A trailing stop starts at the configured distance from entry. It follows
  favorable highs for longs and lows for shorts. Percentage trails use
  those extremes as the reference price. Breakeven moves the stop to the
  entry price. Only tighter stops apply. Adjustments become effective on
  the next candle. Gaps can still cause losses after breakeven.
- Opening orders fill first. Protection applies immediately to an opening
  fill. An intrabar entry first receives protection on the following candle.
  For existing exposure, a gap through either level fills at the open.
  When both levels qualify later in one candle, the configured policy
  resolves the unknown order. Targets respect the replay's limit fill rule.
- Protective exits close the entire remaining position before other intrabar
  orders. Only the winning exit becomes an order and trade. Pending manual
  orders on that exit side are cancelled to avoid accidental reversals.
  Increasing a position recalculates levels from the new average without
  loosening a stop. Partial reductions preserve levels.
- Inspect `replay.get_exit_levels()` for current levels. Automatic results
  include end-of-bar STOPLOSS, TARGET and EXIT_REASON when rules are active.
  Levels clear after a full exit. The trade record retains `execution_price`
  and `exit_reason` for a protective fill. This example uses zero costs and slippage.

```bash
.venv/bin/python -B checks/check_backtest_protection.py
.venv/bin/python -B -m unittest tests.test_backtest_protection
```

### Backtest position sizing and capital

Each call to `set_position_sizing()` replaces the plan. Choose one mode
for automatic entries. All examples assume synthetic prices and lots.

| Mode | Example |
| --- | --- |
| Fixed units | `bt.set_position_sizing(quantity=10)` |
| Fixed lots | `bt.set_position_sizing(lots=2, lot_size=25)` |
| Share of capital allocated to margin | `bt.set_position_sizing(allocation_percent=25, compound=True)` |
| Planned stop risk | `bt.set_stoploss(points=5)` followed by `bt.set_position_sizing(risk_percent=1, lot_size=5)` |

```python
import pandas as pd
from breezex import BacktestEngine

bt = BacktestEngine(initial_capital=10000)
prices = [100, 100, 120, 100, 90]
bars = pd.DataFrame({
    "timestamp": pd.date_range("2026-01-05 09:15", periods=5, freq="min"),
    "open": prices, "high": prices, "low": prices, "close": prices,
    "entry": [True, False, True, False, False],
})
bt.prepare_backtest_data(bars)
bt.set_entry_conditions("entry")
bt.set_exit_conditions(("entry", "==", False))
bt.set_position_sizing(allocation_percent=50, lot_size=5, compound=True)
result = bt.run_backtest(execute_orders=True)
print(result[["POSITION_QTY", "BALANCE", "MARGIN_USED", "AVAILABLE_CAPITAL"]])
print(result.attrs["capital"])
```

The first entry uses 50 units. After a realized gain of INR 1,000,
the second uses 55 units. Closing the second trade releases its margin,
leaving INR 10,450. See `result.attrs["orders"]` for rejected orders
and their rejection reasons.

- `compound=False` bases percentage budgets on starting capital.
  With `compound=True`, the basis is starting capital plus realized P&L less charges.
  Open gains and losses do not change the budget. Fixed sizes stay fixed.
- Allocation and risk orders have unknown quantity until the next opening
  fill. Risk sizing divides the budget by the initial configured stop-loss
  distance at the fill, before trailing adjustments. Both methods round
  down to whole lots and cap size at affordable units. A missing ATR or
  inability to fund one lot rejects the entry. Gaps can exceed planned risk.
- `margin_percent` defaults to 100. For example, 20 reserves 20% of the
  absolute entry value for either direction. This is a simulation assumption,
  independent of broker or exchange margin calculations. Use a positive
  percentage up to 100. Supply the historical contract lot size explicitly.
- Orders consume capital at fill time. An explicit `quantity` on a run or
  replay overrides automatic sizing for that run. Manual orders always
  require explicit units. Lot multiples and margin constraints still apply.
  Fixed orders and reversals are rejected in full if unaffordable.
- Partial exits release margin proportionally. A full close releases it
  all. Losses may drive the balance negative. Closing exposure is still
  allowed. No automatic margin calls or forced liquidation are simulated.
- `replay.get_capital_status()` returns the current snapshot. Automatic
  runs include BALANCE, MARGIN_USED, AVAILABLE_CAPITAL and MARGIN_UTILIZATION
  (percentage of balance, undefined at nonpositive balance). Each run starts
  fresh. `bt.cash` retains the configured starting cash. Inspect the plan with
  `bt.get_position_sizing()` and restore defaults with `bt.clear_position_sizing()`.

```bash
.venv/bin/python -B checks/check_backtest_capital.py
.venv/bin/python -B -m unittest tests.test_backtest_capital
```

### Backtest charges and slippage

Brokerage and slippage configured on BacktestEngine apply to simulated
fills. All other rates default to zero. Supply the applicable rate schedule
for your instrument and dates. These example rates are synthetic and are
not a broker tariff or verified tax table.

```python
import pandas as pd
from breezex import BacktestEngine

bt = BacktestEngine(initial_capital=10000, brokerage=2, slippage=1)
prices = [100, 100, 110]
bars = pd.DataFrame({
    "timestamp": pd.date_range("2026-01-05 09:15", periods=3, freq="min"),
    "open": prices, "high": prices, "low": prices, "close": prices,
    "entry": [True, False, False],
})
bt.prepare_backtest_data(bars)
bt.set_entry_conditions("entry")
bt.set_exit_conditions(("entry", "==", False))
bt.set_charge_schedule(
    effective_from="2026-01-01", exchange_pct=0.02, sebi_pct=0.001,
    stt_buy_pct=0, stt_sell_pct=0.1, stamp_duty_pct=0.01, gst_pct=18,
)
result = bt.run_backtest(execute_orders=True, quantity=10)
print(result[["GROSS_PNL", "SLIPPAGE_COST", "TOTAL_CHARGES", "NET_PNL", "BALANCE"]])
print(result.attrs["costs"])
```

Ten units fill at 101 and 108.90 after 1% adverse slippage. GROSS_PNL
and REALIZED_PNL both show INR 79 before charges. SLIPPAGE_COST of INR 21
is already reflected in the fills. Deducting TOTAL_CHARGES of INR 6.43 once
leaves NET_PNL of INR 72.57 and BALANCE of INR 10,072.57.

- `set_charge_schedule()` sets a complete rate record from an inclusive
  IST fill date. Omit `effective_from` for an undated baseline. The latest
  applicable record wins. Reusing a date replaces that record. Optional
  `brokerage` and `slippage` override the engine configuration for that
  record only. Other omitted components are zero. Before any record applies,
  the engine's brokerage and slippage still apply.
- `get_charge_schedules()` lists configured records. `clear_charge_schedules()`
  restores the engine defaults. Each replay snapshots the schedule at creation.
- The simulation uses percentage points, so 0.05 means 0.05%. Buys slip
  upward and sells downward. Limit and stop-limit prices cap adverse moves.
  Market and stop-market fills can extend beyond the observed candle range.
- Brokerage and `other_charges` are flat INR amounts per fill. The model
  uses slipped turnover for exchange, SEBI, side-specific STT and buy-side
  stamp duty. GST applies to brokerage plus exchange and SEBI fees. Each
  component rounds half-up to paise. Only filled orders incur charges.
- Charges reduce balance immediately, including entry fees for open positions.
  NET_PNL excludes unrealized price movements. Dynamic quantities round down
  to affordable lots after entry fees. Fixed orders are rejected if margin
  and entry fees cannot be funded. Stop-risk budgets exclude future costs.
- Use `replay.get_cost_summary()` or `result.attrs["costs"]` for totals.
  Each trade includes reference and execution prices, turnover, component
  amounts, slippage cost and the effective date under `schedule_from`.

```bash
.venv/bin/python -B checks/check_backtest_costs.py
.venv/bin/python -B -m unittest tests.test_backtest_costs
```

### Intraday and positional backtesting

With `execute_orders=True`, the same entry at ₹100 produces two outcomes.
INTRADAY exits at ₹103 at session close (+₹3). POSITIONAL carries through
the holiday weekend and gaps through the ₹95 stop to ₹90 (−₹10).
This synthetic example uses one unit and zero costs.

```python
import pandas as pd
from breezex import BacktestEngine

bars = pd.DataFrame({
    "timestamp": pd.to_datetime(["2026-01-23 15:28", "2026-01-23 15:29",
                                 "2026-01-27 09:15", "2026-01-27 09:16"]),
    "open": [99, 100, 90, 92], "high": [100, 104, 92, 95],
    "low": [98, 99, 89, 91], "close": [99, 103, 91, 94],
})
bt = BacktestEngine(mode="INTRADAY")
bt.prepare_backtest_data(bars)
bt.set_entry_conditions(("close", "==", 99))
bt.set_stoploss(points=5)
bt.set_trading_session(entry_start="09:15", entry_end="15:30", settle_at_end=True)
intraday = bt.run_backtest(execute_orders=True)
bt.configure_backtest(mode="POSITIONAL")
positional = bt.run_backtest(execute_orders=True)
for result in (intraday, positional):
    exit_trade = result.attrs["trades"][-1]
    print(exit_trade["filled_at"], exit_trade["exit_reason"], result.NET_PNL.iloc[-1])
```

- `set_trading_session()` replaces all rules for the next replay. Calling it
  without arguments restores defaults. Inspect them with `get_trading_session()`.
- Use IST HH:MM for `entry_start`, `entry_end`, `exit_start` and `exit_end`.
  Starts are inclusive and ends exclusive at fill time. Intrabar entries
  require the whole candle inside the window. Entry rules cover increases
  in exposure. Exit windows apply to strategy exits only. Manual reductions,
  protective orders and timed exits remain available.
- INTRADAY squares off at scheduled close or an earlier `squareoff_time`.
  A candle spanning the cutoff exits at its close. A missing cutoff bar
  defers the exit to the next observed open with `delayed_exit=True`.
- POSITIONAL and SWING carry overnight. For a three-session limit use
  `bt.set_trading_session(max_holding_days=3, squareoff_time="15:15")`.
  The cutoff applies only on the final holding day. Without a day limit
  there is no daily square-off in these modes. The entry session counts
  as day one. The calendar uses weekdays outside its holiday coverage.
  `max_holding_bars` counts the entry candle as bar one.
- By default a truncated replay can leave exposure open. Set
  `settle_at_end=True` to cancel pending orders and close remaining exposure
  at the final observed close. Timed exits use configured costs and slippage.
  Inspect `EXIT_REASON` and the trade records in `result.attrs["trades"]`.

Run the offline comparison and tests from the BreezeX directory.

```sh
.venv/bin/python -B checks/check_backtest_sessions.py
.venv/bin/python -B -m unittest tests.test_backtest_sessions
```

### Futures and options backtesting

Use one NFO contract per single-leg replay. Supply historical futures prices or option
premiums as OHLC candles. The example assumes `bars` holds one call contract.
The terms are illustrative.

```python
from breezex import BacktestEngine

bt = BacktestEngine(mode="POSITIONAL")
bt.prepare_derivative_data(
    bars, timeframe=1, symbol="DEMO", instrument="CE",
    expiry="2026-01-27", strike=100, lot_size=25,
    direction="SHORT", margin_per_lot=500,
)
bt.set_position_sizing(lots=2)
bt.set_entry_conditions(("close", ">", 10))
bt.set_exit_conditions(("close", "<", 8))
result = bt.run_backtest(execute_orders=True)
print(result.attrs["contract"], result.attrs["trades"])
```

- Choose `FUT` without a strike, or `CE` / `PE` with a positive strike.
  Supply the actual historical expiry and lot size. Set `is_index=True`
  for the index expiry session calendar. Verify that the supplied series
  matches the contract. BreezeX does not look up listings or roll contracts.
- Automatic BUY signals open the selected direction (default LONG).
  SELL signals close it. A SHORT entry sells and its exit buys.
  Manual orders use their literal sides. The default is one lot.
  Explicit quantities are units and must be whole lots. Clear an old
  sizing plan with `clear_position_sizing()` before changing lot sizes.
- Long options reserve the premium. Short options require a fixed INR
  `margin_per_lot`. Futures default to full entry value and support fixed
  margin per lot or percentage sizing margin. These are simulation inputs.
  Broker margin changes, daily variation settlement and offsets across legs
  are outside this model.
- At the observed expiry session close, remaining exposure exits at the
  contract close with configured slippage and charges (`EXPIRY`). Pending
  orders are cancelled. This models liquidation before exercise. There is
  no intrinsic-value settlement or physical delivery. Later candles are
  rejected. A truncated series follows the usual `settle_at_end` setting.
- Inspect `get_backtest_contract()` for current terms. Preparing ordinary
  candles clears the binding. Existing replay snapshots retain their terms.

Run the synthetic comparison with
`.venv/bin/python -B checks/check_backtest_derivatives.py`.

### Multi-leg options backtesting

Use `run_multileg_backtest()` to trade a spread, straddle, strangle, condor
or ratio strategy as one basket. Supply two or more named CE or PE legs
on the same underlying and expiry. Use premium candles for each leg.
This synthetic call spread assumes `lower_bars` and `upper_bars` are
one-minute DataFrames with identical candle intervals.

```python
from breezex import BacktestEngine

bt = BacktestEngine(mode="POSITIONAL", brokerage=1)
bt.set_entry_conditions(("lower_close", "==", 9))
legs = {
    "lower": dict(data=lower_bars, instrument="CE", strike=100, direction="LONG"),
    "upper": dict(data=upper_bars, instrument="CE", strike=110, direction="SHORT",
                  margin_per_lot=500),
}
result = bt.run_multileg_backtest(
    legs, symbol="DEMO", expiry="2026-01-27", lot_size=25,
    stop_loss=100, target=200,
)
print(result[["lower_qty", "upper_qty", "EQUITY", "NET_PNL", "EXIT_REASON"]])
print(result.attrs["trades"])
```

- Strategies see the first leg's OHLC by default. Pass `signal_data` for a
  separate NSE signal series. Each leg adds a lowercase `<name>_close`
  column. All series must align exactly even with `strict=False`.
- BUY opens all legs at the next observed open and SELL closes them together.
  Each leg defaults to one lot. Set `lots` on individual legs for ratios.
  Short legs require fixed INR margin per lot. Long legs reserve premium.
  Combined margin plus entry charges must fit the shared realized balance.
  No hedge margin discounts, partial fills or calendar spreads are modeled.
- Basket `stop_loss` and `target` are positive INR thresholds on combined
  unrealized P&L before fees, sampled at candle close. The next open may
  gap beyond a threshold. Session and expiry exits still apply. Use a
  fresh engine or call `clear_position_sizing()` and `clear_exit_rules()`
  to remove single-position settings before running a basket.
- `NET_PNL` tracks realized P&L less all charges. `EQUITY` includes open
  P&L. Each `<name>_pnl` includes that leg's open P&L and charges.
  Result attributes include `contracts`, `orders`, `trades`, `capital`,
  `costs` and `leg_costs`. Order IDs include leg names. Use `basket_id`
  to group entries and exits.

Run `.venv/bin/python -B checks/check_backtest_multileg.py` from BreezeX.
The synthetic spread earns ₹75 before four ₹1 fees and ₹71 after fees.

### Trade logs and detailed backtest reports

Pass the complete DataFrame from `run_backtest(execute_orders=True)` or
`run_multileg_backtest(...)`. Generate the report before filtering the
result or saving it as CSV, which drops execution metadata. Signal-only
runs and manual replay histories lack the required account records.

```python
log = bt.get_trade_log(result)
print(log[["entry_time", "exit_time", "direction", "quantity", "net_pnl"]])

report = bt.get_backtest_report(result)
print(report["summary"])
print(report["daily"][["date", "equity_change", "closing_equity"]])

# Choose a fresh filename. Existing archives are never overwritten.
bt.export_backtest_report(result, "backtest_report.zip")
```

The ZIP contains eight CSV files with the same names as the report sections.

| Section | Contents |
| --- | --- |
| `summary` | Strategy, capital, returns, closed-trade statistics and drawdown |
| `costs` | Itemized charges, slippage and realized results |
| `orders` | All orders, including pending, expired, cancelled and rejected orders |
| `fills` | Executions with timestamps, prices, sides, fees and order IDs |
| `trade_log` | One row per entered position or basket leg, including open positions |
| `trades` | One row per strategy trade, grouping all legs of each basket |
| `equity` | Candle-close equity, unrealized P&L, margin and drawdown |
| `daily` | Changes in equity and realized results by observed IST session |

Amounts are INR. `net_pnl` deducts all incurred charges from realized P&L.
Execution prices already include slippage. `mtm_pnl` also includes open
positions marked at the latest close. Win rates count closed trades only.
Durations include overnight gaps and use simulated fill times. Drawdown
uses candle-close equity starting from initial capital. Peak margin is
sampled at candle close and can miss positions opened and closed in one bar.

Run `.venv/bin/python -B checks/check_backtest_reports.py` for a synthetic
overnight example. It validates the archive in a temporary directory.

### Advanced performance metrics and risk analysis

Pass an executed single-instrument or multi-leg result to the engine.

```python
metrics = bt.get_performance_metrics(result, sessions_per_year=252, risk_free_pct=0)
for key in ("profit_factor", "expectancy", "sharpe_ratio", "sortino_ratio",
            "calmar_ratio", "max_drawdown_pct", "max_underwater_bars"):
    print(key, metrics[key])
```

The same fields appear in `get_backtest_report(result)["summary"]` and
`summary.csv`. Both the report and ZIP export accept the same optional
settings. Supply the effective annual risk-free rate in percentage points
from 0 to 100 and an integer annual session count from 1 to 366.

- **Trade statistics** use closed trades after costs. A basket counts once.
  Profit factor divides total gains by absolute losses. Payoff ratio
  divides average win by average loss magnitude. Expectancy is mean net
  INR per closed trade. Breakeven trades interrupt winning and losing streaks.
- **Session returns** use change in marked equity divided by opening equity.
  Daily `return_pct` includes open P&L and the first observed session.
  Each observed date counts once, including partial sessions. No missing
  dates are imputed. Annualized return compounds the observed growth over
  the configured session count. Short samples can produce extreme estimates.
- **Volatility and ratios** use sample standard deviation and square-root
  annualization. Sharpe uses average return above the daily equivalent of
  the risk-free rate. Sortino uses the same excess return and the root mean
  square of shortfalls across all sessions. Calmar divides annualized
  return by maximum candle-close drawdown percentage. Recovery factor divides
  marked net profit by maximum INR drawdown. Equity `underwater_bars` counts
  consecutive candle closes below the running peak.
- **Historical tail risk** requires at least 20 sessions. The 95% VaR is
  the negative empirical fifth percentile using nearest rank. CVaR is the
  negative mean of the worst 5% of returns, weighting a partial observation
  at the boundary. Positive values indicate losses. These describe the sample.
- Undefined ratios return `None` and export as blank cells. Annualized
  metrics require two sessions. Nonpositive opening equity makes aggregate
  session return statistics unavailable. Annualized growth also requires
  positive ending equity.

Run `.venv/bin/python -B checks/check_backtest_performance.py` for a
synthetic daily example with a 10% gain followed by a 10% decline.

### Equity curve, drawdown charts and backtest visualization

Use the complete executed result from a single-instrument or multi-leg run.

```python
path = bt.export_backtest_chart(result, "backtest.html", title="Strategy performance")
print(path.resolve().as_uri())
```

Open the printed link in a browser. Choose a new filename for each export.
For an HTML string in memory, use `bt.plot_backtest(result)`. Both methods
work offline without extra plotting packages. The HTML embeds the displayed
strategy name, account values and timestamps.

- The equity curve includes charges and open P&L. The dashed horizontal
  line shows starting capital.
- The drawdown chart plots percentages below the running peak as negative
  values. The summary and inspector show loss magnitudes.
- Move the pointer over either chart or use the slider and arrow keys to
  inspect the same candle on both. Candle closes are equally spaced in
  observation order. Timestamps use IST. The charts remain visible when
  JavaScript is disabled.
- Daily bars show changes in equity across observed sessions. Hover over a
  bar for the date and amount. Large runs embed every candle in the file.

Run `.venv/bin/python -B checks/check_backtest_charts.py` for a synthetic
example written to a temporary folder. Supply an optional output path to
keep the dashboard elsewhere.

### Strategy parameter optimization and grid search

Call `grid_search()` or its alias `optimize_strategy()` after preparing data.
The example assumes enough candles for the longest EMA and a common
warm-up period. Each trial executes orders against the same input snapshot.

```python
bt.register_strategy("EMA_CROSSOVER")
bt.set_trading_session(settle_at_end=True)
search = bt.grid_search(
    {"fast_ema": [3, 6, 9], "slow_ema": [8, 12, 18]},
    constraint=lambda p: p["fast_ema"] < p["slow_ema"],
    objective="net_pnl", quantity=10, min_trades=1,
)
print(search["trials"][["rank", "params", "status", "score"]])
if search["best_result"] is not None:
    print(search["best_params"], search["best_score"])
    report = bt.get_backtest_report(search["best_result"])
```

- Grid values are nonempty lists, tuples or ranges. The Cartesian product
  is limited to `max_runs=1000` before filtering. Raise this explicitly for
  larger runs. Execution defaults to one worker. Ties preserve input order.
- The default objective is `return_pct` including open P&L. `net_pnl`
  includes realized P&L less all paid charges. Return and ratio objectives
  are maximized. Risk and cost objectives such as `max_drawdown_pct` are
  minimized. Override with `maximize=True` or `False`. The report settings
  `sessions_per_year` and `risk_free_pct` are supported.
- Each row has status `RANKED`, `FILTERED`, `MIN_TRADES` or `UNDEFINED`.
  The default minimum is one closed trade. If none qualify, `best_params`,
  `best_score`, `best_metrics` and `best_result` are all `None`. Only the
  winning full result is retained. The source engine remains unchanged.
- Registered callbacks receive the trial parameters merged with their fixed
  arguments. For baskets pass `multileg` as a dictionary of arguments for
  `run_multileg_backtest`, including `legs`, and omit `quantity`.
- For rules, stops, sizing or other settings, supply `configure(trial, params)`
  to apply all grid values yourself. The hook runs on a fresh engine per
  trial. Use deterministic callbacks without shared mutable state. Errors
  propagate. Use constraints to exclude invalid combinations in advance.

```python
def configure(trial, params):
    trial.set_stoploss(points=params["stop"])
    trial.set_target(points=params["target"])

search = bt.grid_search(
    {"stop": [2, 4], "target": [6, 8]}, configure=configure,
    objective="max_drawdown_pct", min_trades=2,
)
```

Scores describe the supplied sample. Check selected settings on separate
unseen data before interpreting them as evidence of future performance.
Run `.venv/bin/python -B checks/check_backtest_optimization.py` to compare
a synthetic search winner with a direct replay.

### Walk-forward optimization and out-of-sample validation

Use `walk_forward()` or `walk_forward_optimization()` after preparing candles.
For each fold, the engine ranks candidates on the training window and
replays only its winner on the following held-out window. The example
uses 120 synthetic candles with 20 already marked for warm-up.

```python
bt.register_strategy("EMA_CROSSOVER")
wf = bt.walk_forward(
    {"fast_ema": [3, 6], "slow_ema": [8, 12]},
    train_bars=40, test_bars=20, objective="net_pnl", quantity=10,
)
print(wf["folds"][["fold", "params", "train_score", "test_score", "status"]])
print(wf["summary"])
for fold, result in wf["results"].items():
    report = bt.get_backtest_report(result)
    print(fold, report["summary"]["net_pnl"])
```

- Lengths count observed candles. For a single holdout, choose lengths
  that cover the available history after warm-up and the optional gap.
  Training rolls by `step_bars` (default `test_bars`). Set `expanding=True`
  to keep the training start fixed. Later training can include past tests.
  Steps shorter than the test window are rejected. Only complete folds run.
- `gap_bars` defaults to zero. Gap bars are excluded from scoring and trading.
  Each replay prepends the previous `warmup_bars` observations for indicators
  and callback history, which may include gap bars. The default is the
  original warm-up count. Originally reserved rows never become scored rows.
- Each window starts flat with the same initial capital. Positions settle
  at its final observed close, including applicable execution costs. These
  overrides are local to validation. The summary adds tested net P&L and
  divides by initial capital for the non-compounded percentage return.
  It excludes training results, skipped folds and incomplete trailing bars.
- `min_trades` applies during selection only. A `NO_WINNER` fold has no test
  result. A `TESTED` fold can have zero trades or an undefined test score.
  The results dictionary uses one-based fold numbers and supports the
  existing reports and charts. The summary returns `None` for P&L and
  return when no fold qualifies.
- Grid search objectives, constraints, callbacks and `multileg` arguments
  are supported. `max_runs` applies per training grid. A `configure` hook
  runs only during training and must preserve the data and starting capital.
  Use causal input features and deterministic callbacks without shared state
  or external access to later prices. Keep a separate final holdout if you
  revise the grid after reviewing test scores.

Run `.venv/bin/python -B checks/check_backtest_walk_forward.py` to verify
the three-fold example offline.

### Monte Carlo simulation and strategy robustness testing

Pass an executed backtest or the complete dictionary from `walk_forward()`.
Walk-forward inputs pool only tested folds in chronological order. The
simulation uses one starting balance for the pooled sequence. Each closed
basket counts once. Open trades and their charges are excluded. At least
one closed trade is required. A single outcome gives a constant sample.

```python
mc = bt.monte_carlo(result, simulations=1000, seed=42, drawdown_limit_pct=5)
print(mc["summary"])
print(mc["percentiles"][["net_pnl", "max_drawdown_pct"]])
stress = bt.stress_test(result, cost_multiplier=2, remove_best=1)
print(stress[["closed_trades", "net_pnl"]])
```

- Default `method="bootstrap"` samples net INR outcomes with replacement.
  Use `block_size=3` to sample consecutive groups of three, wrapping at
  the end and trimming to the original trade count. Groups can cross fold
  boundaries. With `method="shuffle"`, each trade appears once and
  total P&L stays fixed. This isolates sensitivity to trade order.
- `baseline` follows historical order. `simulations` contains one row per
  path. `percentiles` uses linear interpolation at 5, 25, 50, 75 and 95%.
  A fixed integer seed makes runs repeatable without changing global
  random state. The default drawdown threshold is 20%.
- Summary percentages count paths ending in loss, touching zero or
  negative equity at least once (ruin), or reaching the specified peak
  drawdown threshold. Paths continue after depletion. These are simulated
  frequencies conditional on the sample, not forecasts.
- `stress_test()` compares the baseline, increased charges, increased
  slippage, both cost shocks, omission of the largest positive net trades
  and the combined scenario. Only incremental costs are deducted because
  the original P&L already includes charges and slippage. Multiplying zero
  costs leaves them unchanged.
- Both tools use fixed-size historical outcomes and measure drawdown at
  trade closes. They do not rerun order matching, margin checks, sizing
  or intratrade price moves. Candle-based report drawdown may differ.

Run `.venv/bin/python -B checks/check_backtest_robustness.py` for a seeded
example with 12 synthetic trades.

### Multi-strategy comparison and portfolio backtesting

To rank existing executed results without rerunning strategies, call
`BacktestEngine.compare_strategies({"Trend": result_a, "Hedge": result_b})`.
The default ranking uses marked return. Grid search objectives, direction
overrides and annualization settings are supported. Ties retain input
order and undefined scores have no rank. All members must have identical
candle timestamps and closing times. Use comparable warm-up periods.

To simulate a portfolio, prepare each strategy on its own engine. In this
example, `trend` and `hedge` already have data, rules, costs and sizing.

```python
from breezex import BacktestEngine

bt = BacktestEngine(initial_capital=10000)
portfolio = bt.run_portfolio_backtest(
    {"Trend": trend, "Hedge": hedge},
    allocations={"Trend": 60, "Hedge": 30},
)
print(portfolio["comparison"][["rank", "initial_capital", "net_pnl", "contribution_pct"]])
print(portfolio["correlation"])
print(portfolio["summary"]["closing_equity"])
report = bt.get_backtest_report(portfolio["result"])
```

- The portfolio engine supplies starting capital only. Each strategy
  runs independently with its own execution, margin, session and sizing
  settings on a copy of its prepared data. To override units pass
  `{"engine": trend, "quantity": 10}`. For a basket pass
  `{"engine": options_engine, "multileg": basket_arguments}`, including
  the legs and contract terms used by `run_multileg_backtest()`.
- Positive percentage allocations may total up to 100. Explicit allocations
  round down to paise and remaining capital stays idle. Omit allocations for
  equal shares with the rounding remainder assigned to the last member.
  Allocations constrain capital and do not scale fixed quantities. Strategies
  cannot borrow from one another. There is no cross-margin, position netting
  or rebalancing.
- `results` holds individual executed frames. The combined `result` works
  with reports and charts. Its attributes include `allocations` in INR and
  `idle_cash`. Orders and trades identify the member. Portfolio drawdown
  uses combined candle-close equity. Contributions use marked P&L divided
  by total starting capital, expressed in percentage points.
- Correlation uses paired daily equity returns. Insufficient observations
  and constant returns yield NaN. Equal timestamps do not guarantee
  equivalent risk or transaction cost assumptions.

Run `.venv/bin/python -B checks/check_backtest_portfolio.py` to verify
an offline example with two synthetic daily series and a 10% cash reserve.

### Backtesting performance and parallel execution

Use `workers` and `backend` on `grid_search()`, `optimize_strategy()`,
`walk_forward()`, `walk_forward_optimization()` and `run_portfolio_backtest()`.
The default `workers=1` runs in the caller. Choose a positive worker count
based on available memory and CPUs. Each active replay needs its own data
and execution state.

```python
# bt already has prepared candles and a registered EMA_CROSSOVER strategy.
grid = {"fast_ema": [3, 4, 5, 6], "slow_ema": [8, 12, 18]}
search = bt.grid_search(grid, workers=2, backend="thread", quantity=10)
print(search["best_params"], search["best_score"])
```

- Threads are the default parallel backend. Callbacks must be thread-safe
  and deterministic. CPU-heavy Python callbacks may see limited speedup.
- For separate CPU processes use `backend="process"` in an importable
  Python script. Put execution inside `if __name__ == "__main__":` and
  define strategy callbacks at module scope. Callbacks, parameters and
  input data must support pickling. Use threads for local callbacks and
  interactive sessions. Startup and data transfer can dominate small jobs.
- The executor limits pending jobs to the worker count. Grid constraints
  and configuration hooks run in the caller. Each walk-forward fold runs
  its training grid in parallel, then tests the winner before advancing.
  Portfolio workers execute independent members. Candle order within a
  replay stays chronological. Ranking ties and portfolio member order
  follow input order. Worker exceptions propagate to the caller.
- Replays cache the current candle time. Summary-only metrics skip building
  the orders, fills and grouped trade tables. Full reports remain available.

Run `.venv/bin/python -B checks/check_backtest_parallel.py` for an offline
timing comparison that also verifies rankings, trades and the best result.

## What's new in 0.9.0 • Phase 8

The [technical indicator framework](#technical-indicator-framework) works with
local DataFrames, historical data and live candle snapshots. The release includes
52 built-in calculations. See the [Phase 8 validation guide](docs/VALIDATION_PHASE8.md)
and [offline strategy example](examples/phase8_strategy.py).

```bash
.venv/bin/python -B checks/check_phase8.py
.venv/bin/python -B examples/phase8_strategy.py
```

[Moving averages](#moving-averages), [momentum indicators](#momentum-indicators),
[trend indicators](#trend-indicators), [volatility indicators](#volatility-indicators),
[volume indicators](#volume-indicators), [advanced indicators](#advanced-indicators),
[crossover signals](#crossover-signals), [candlestick patterns](#candlestick-patterns),
[support and resistance](#support-and-resistance), [price action and breakouts](#price-action-and-breakouts),
[multi-timeframe analysis](#multi-timeframe-analysis), [strategy signals](#strategy-signals)
and [indicator caching](#indicator-caching)
are available through both the standalone engine and the strategy client.
[Live indicators](#live-indicators) require the BreezeX client.

## Technical indicator framework

Use the standalone engine without credentials or call the same methods on
an existing `BreezeX` client. The calculations make no broker requests.

```python
import pandas as pd
from breezex import IndicatorEngine

engine = IndicatorEngine()
print(engine.get_supported_indicators())
bars = pd.DataFrame({
    "high": [102, 104, 103, 110],
    "low": [98, 100, 99, 100],
    "close": [100, 103, 101, 109],
    "is_closed": [True, True, True, False],
})
change = engine.calculate_indicator(bars, "CHANGE", period=1, completed_only=True)
print(change.tolist())  # [nan, 3.0, -2.0, nan]
result = engine.calculate_indicators(
    bars, {"HL2": True, "HLC3": {}, "CHANGE": [1, 2]}, completed_only=True
)
print(result)
```

| Built-in | Calculation |
| --- | --- |
| `HL2` | Mean of high and low |
| `HLC3` | Mean of high, low and close |
| `CHANGE` | Close minus the close a positive integer number of bars earlier, default 1 |

Single calculations return a Series or a multi-output DataFrame. Batch
calculations return a copy with additional columns such as `CHANGE_1`.
Duplicate output names raise `ValidationError`. Inputs are case-insensitive.
Pass one instrument and timeframe per frame, ordered oldest first. Timestamps
or a DatetimeIndex, when present, must be unique and increasing. Otherwise
row order determines chronology. Missing observations are never forward-filled.

By default the calculation includes running candles. With `completed_only=True`,
the engine requires `is_closed` or `is_complete` and filters on all available
flags before calculating. Excluded and warm-up rows retain their index with
missing values. Use `include_quality=True` for historical quality flags.
Live `is_partial` describes coverage separately from closure. If you already
filtered candles during retrieval, you can calculate directly on those rows.

### Moving averages

All five methods accept a DataFrame, a positive integer period (default 20),
a numeric source column (default `close`) and `completed_only` (default False).
Each returns an index-aligned Series. The same methods work on `BreezeX` and
`IndicatorEngine`.

```python
from breezex import IndicatorEngine

engine = IndicatorEngine()
# df contains chronological candles for one instrument.
df["SMA_20"] = engine.sma(df, period=20)
df["EMA_9"] = engine.ema(df, period=9)
df["WMA_14"] = engine.wma(df, period=14, source="high")
df["DEMA_10"] = engine.dema(df, period=10)
df["TEMA_10"] = engine.tema(df, period=10)
```

For batch calculation, start with candles that do not already have the
requested output columns. On historical frames with quality flags or live
frames with closure flags, use the following pattern.

```python
result = engine.calculate_indicators(
    bars, {"sma": [3], "ema": [2, 3], "wma": {"period": 2, "source": "high"}},
    completed_only=True,
)
```

| Method | Calculation | First result after |
| --- | --- | --- |
| `sma()` | Arithmetic mean of the last n values | n bars |
| `ema()` | Simple-average seed, then exponential smoothing with weight 2 / (n + 1) | n bars |
| `wma()` | Linear weights from 1 for the oldest value to n for the newest | n bars |
| `dema()` | 2 × E1 − E2 | 2n − 1 bars |
| `tema()` | 3 × E1 − 3 × E2 + E3 | 3n − 2 bars |

E1 is the EMA of the source, E2 is the EMA of E1 and E3 is the EMA of E2.
Each stage seeds independently. A missing source value restarts warm-up.
Excluded candles are skipped before calculation and show missing results
in their original rows. A period of 1 returns the source values.

```bash
python -B checks/check_moving_averages.py
python -B -m unittest tests.test_moving_averages
```

### Momentum indicators

Use the same methods on an existing BreezeX client or the standalone engine.
This example uses synthetic candles and runs without a broker connection.

```python
import pandas as pd
from breezex import IndicatorEngine

engine = IndicatorEngine()
close = pd.Series([100, 102, 101, 105, 104, 103, 106, 109] * 6)
bars = pd.DataFrame({"high": close + 2, "low": close - 1, "close": close})
rsi = engine.rsi(bars, period=14)
macd = engine.macd(bars, fast_period=12, slow_period=26, signal_period=9)
stoch = engine.stochastic(bars, period=14, smooth_k=3, smooth_d=3)
cci = engine.cci(bars, period=20)
roc = engine.roc(bars, period=10)
print(macd.tail())
print(stoch.tail())
```

| Method | Output | First valid bar with defaults |
| --- | --- | --- |
| `rsi()` | RSI, Wilder smoothing over 14 changes | 15 |
| `macd()` | MACD, MACD_SIGNAL, MACD_HIST | 26 for line, 34 for signal and histogram |
| `stochastic()` | STOCH_K, STOCH_D | 16 for K, 18 for D |
| `cci()` | CCI, typical price with 20-bar mean absolute deviation | 20 |
| `roc()` | ROC, percentage change from 10 bars earlier | 11 |

RSI, MACD and ROC accept `source="close"` or another numeric column.
MACD uses independently SMA-seeded fast and slow EMAs. The signal is an
EMA of the line and the histogram is line minus signal. Stochastic uses
the rolling high and low, then simple averages for K and D. Set
`smooth_k=1` for unsmoothed K. CCI uses a scaling constant of 0.015.

Flat prices return 50 for RSI and zero for CCI after warm-up. A zero
high-low range gives raw stochastic K of 50. ROC returns NaN for a missing
or zero reference price and uses only the two endpoints. Missing source
values restart RSI and MACD smoothing. All methods support `completed_only`
on frames with closure or quality metadata.

```python
result = engine.calculate_indicators(bars, {
    "rsi": [7, 14],
    "macd": {"fast_period": 12, "slow_period": 26, "signal_period": 9},
    "stochastic": True,
    "cci": [20],
    "roc": [10],
})
print(result[["RSI_14", "MACD_HIST", "STOCH_K", "CCI_20", "ROC_10"]].tail())
```

```bash
python -B checks/check_momentum.py
python -B -m unittest tests.test_momentum
```

### Trend indicators

Use the standalone engine below or the same methods on a BreezeX client.
The example uses synthetic prices and requires no credentials.

```python
import pandas as pd
from breezex import IndicatorEngine

engine = IndicatorEngine()
close = pd.Series([100, 102, 105, 103, 101, 98, 95, 97, 99, 104] * 4)
bars = pd.DataFrame({"high": close + 1, "low": close - 1, "close": close})
trend = engine.supertrend(bars, period=10, multiplier=3)
strength = engine.adx(bars, period=14)
sar = engine.parabolic_sar(bars, step=0.02, max_step=0.2)
aroon = engine.aroon(bars, period=14)
result = bars.join([trend, strength, sar, aroon])
print(result.tail())
```

| Method | Output columns | First valid bar at defaults |
| --- | --- | --- |
| `supertrend()` | SUPERTREND, SUPERTREND_DIRECTION, SUPERTREND_UPPER, SUPERTREND_LOWER | 10 |
| `adx()` | ADX, PLUS_DI, MINUS_DI | 28 for ADX, 15 for DI |
| `parabolic_sar()` | PARABOLIC_SAR (Series) | 2 |
| `aroon()` | AROON_UP, AROON_DOWN, AROON_OSC | 15 |

- Supertrend starts on the upper band (−1). A close strictly above it changes
  direction to +1. A close strictly below the lower band switches back to −1.
  The active line follows the lower band at +1 and upper band at −1. The
  first true range is high minus low. Later ranges include prior-close gaps.
- ADX uses Wilder smoothing of directional movement and true range, then of
  DX. Tied directional moves contribute zero. Flat windows return zero after
  warm-up.
- Parabolic SAR initializes from the first two bars. Equal directional moves
  start upward. The projected stop is constrained by the two prior bars.
  Strict crossings reverse the direction and reset acceleration. Use
  `0 < step <= max_step <= 1`.
- Aroon uses the most recent high and low extremes over period + 1 bars.
  The oscillator equals up minus down. Flat windows give 100 for each side.
- A missing required price restarts warm-up. All four methods support
  `completed_only=True` on candle frames with closure or quality metadata.

For default settings, the batch result has the same columns as the joined
result above. Explicit periods in a batch add a period suffix to each output.

```python
batch = engine.calculate_indicators(bars, {
    "supertrend": True, "adx": True, "parabolic_sar": True, "aroon": True,
})
pd.testing.assert_frame_equal(batch, result)
```

```bash
python -B checks/check_trend.py
python -B -m unittest tests.test_trend
```

### Volatility indicators

Use the same methods on a BreezeX client or on the standalone engine.
ATR returns a Series. Each channel returns a three-column DataFrame.

```python
import pandas as pd
from breezex import IndicatorEngine

engine = IndicatorEngine()
close = pd.Series([100, 102, 105, 104, 99, 97, 98, 103] * 4)
bars = pd.DataFrame({"high": close + 1, "low": close - 1, "close": close})
atr = engine.atr(bars, period=14)
bb = engine.bollinger_bands(bars, period=20, std_dev=2)
kc = engine.keltner_channel(bars, period=20, atr_period=10, multiplier=2)
result = bars.join([atr, bb, kc])
print(result.tail())
```

| Method | Output | First valid bar at defaults |
| --- | --- | --- |
| `atr()` | ATR | 14 |
| `bollinger_bands()` | BB_UPPER, BB_MIDDLE, BB_LOWER | 20 |
| `keltner_channel()` | KC_UPPER, KC_MIDDLE, KC_LOWER | 20 |

ATR uses Wilder smoothing. The first true range is high minus low. Later
bars also account for gaps from the previous close. Bollinger Bands use a
simple moving average plus or minus `std_dev` times the population standard
deviation (ddof=0). Keltner Channels use an SMA-seeded exponential moving
average plus or minus `multiplier` times ATR. The middle line becomes
available after `period` bars and the outer lines after the longer of
`period` and `atr_period`.

Both channel methods default to `source="close"`. Keltner always uses high,
low and close for ATR, even when another column supplies its middle line.
Missing required values restart warm-up. Use `completed_only=True` on
candles with quality or closure flags to skip running bars.

```python
batch = engine.calculate_indicators(bars, {
    "atr": True, "bollinger_bands": True, "keltner_channel": True,
})
pd.testing.assert_frame_equal(batch, result)
```

```bash
python -B checks/check_volatility_indicators.py
python -B -m unittest tests.test_volatility_indicators
```

### Volume indicators

Use chronological candles with **per-candle volume**. Convert cumulative daily
totals to candle volumes first. Negative volumes raise `ValidationError`.

```python
import pandas as pd
from breezex import IndicatorEngine

engine = IndicatorEngine()
close = pd.Series([100, 102, 101, 103, 102] * 5)
bars = pd.DataFrame({
    "timestamp": pd.date_range("2026-12-28 09:15", periods=25, freq="5min"),
    "high": close + 1, "low": close - 1, "close": close,
    "volume": [100, 200, 150, 300, 120] * 5,
    "is_closed": [True] * 24 + [False],
})
result = engine.calculate_indicators(bars, {
    "vwap": True, "obv": True, "mfi": [14], "volume_sma": [20]
}, completed_only=True)
print(result[["VWAP", "OBV", "MFI_14", "VOLUME_SMA_20"]].tail())
```

The same methods work on a BreezeX client. With `completed_only=True`,
supply `is_closed` or `is_complete`. Open rows stay aligned with the input
and show missing results.

- `engine.vwap(bars)` weights typical price (mean of high, low and close)
  by volume. It resets each IST date using `timestamp` or a DatetimeIndex.
  Naive times are treated as IST. Without timestamps or with `reset_daily=False`,
  it uses one cumulative series. Missing inputs skip that row. Zero volume
  leaves VWAP unchanged, with no value until the first positive volume.
- `engine.obv(bars)` starts at the first volume, adds volume on higher closes,
  subtracts it on lower closes and holds steady on equal closes. Missing
  volume or close starts a new run at the next valid candle.
- `engine.mfi(bars, period=14)` needs 14 typical-price changes (15 prices)
  and corresponding volumes. A window with no directional flow returns 50.
- `engine.volume_sma(bars, period=20)` averages 20 consecutive known volumes,
  including zeros.

Run the offline checks from the BreezeX directory.

```bash
.venv/bin/python -B checks/check_volume_indicators.py
.venv/bin/python -B -m unittest tests.test_volume_indicators tests.test_live_candles
```

### Advanced indicators

This offline example uses synthetic daily candles. You can also call each
method on an IndicatorEngine or BreezeX client with `completed_only=True`
when your candles have completion flags.

```python
import pandas as pd
from breezex import IndicatorEngine

close = pd.Series(range(100, 180))
bars = pd.DataFrame({
    "timestamp": pd.bdate_range("2026-01-01", periods=len(close)),
    "high": close + 2, "low": close - 2, "close": close,
})
result = IndicatorEngine().calculate_indicators(bars, {
    "ichimoku": True, "donchian_channel": True, "pivot_points": True,
})
print(result.tail())
```

- `ichimoku(bars, conversion_period=9, base_period=26, span_b_period=52, displacement=26)`
  returns `TENKAN`, `KIJUN`, `SENKOU_A`, `SENKOU_B` and `CHIKOU_CURRENT`.
  The cloud is shifted forward within the input index. With the defaults,
  both spans are available from candle 78. Chikou holds the current close.
  For charting only, plot it 26 bars earlier. Using that backdated series
  in a strategy would reveal future prices.
- `donchian_channel(bars, period=20)` returns the highest high, midpoint and
  lowest low as `DC_UPPER`, `DC_MIDDLE` and `DC_LOWER`. The window includes
  the current bar. Use the previous row's channel for a prior-range comparison.
- `pivot_points(bars)` returns classic floor pivots (`PIVOT`, `R1`–`R3`,
  `S1`–`S3`) using the previous observed IST date's high, low and last close.
  Supply a timestamp column or DatetimeIndex for intraday bars. Naive times
  are treated as IST. Without dates each row represents one period.
  The first period has no levels. Missing HLC values invalidate the source
  date. Include the full prior session because absent rows cannot be detected.

```bash
.venv/bin/python -B checks/check_advanced_indicators.py
.venv/bin/python -B -m unittest tests.test_advanced_indicators
```

### Crossover signals

`crossover(data, left, right)` is true when the left column moves from at or
below the right value to strictly above it. `crossunder()` checks the opposite
direction. Touching the reference alone produces no signal. Use a column
name or a numeric threshold for the right side, such as
`ta.crossover(data, "close", 2.5)`.

```python
import pandas as pd
from breezex import IndicatorEngine

ta = IndicatorEngine()
bars = pd.DataFrame({"close": [3, 2, 1, 2, 3, 2, 1]})
data = ta.calculate_indicators(bars, {"sma": [2, 3]})
data["up"] = ta.crossover(data, "SMA_2", "SMA_3")
data["down"] = ta.crossunder(data, "SMA_2", "SMA_3")
print(data)
```

The first comparison is missing (`pd.NA`), as are comparisons involving
missing values on either bar. With `completed_only=True`, calculations compare
consecutive completed candles and leave open rows missing. Apply this option
to both the source indicators and the signals using the same completion flags.

For batch use, calculate the source columns first, then pass
`{"crossover": {"left": "SMA_2", "right": "SMA_3"}}` to
`calculate_indicators(data, ...)`. These methods only return signals and
never submit orders.

```bash
.venv/bin/python -B checks/check_crossovers.py
.venv/bin/python -B -m unittest tests.test_crossovers
```

### Candlestick patterns

Use `detect_patterns(bars)` for all ten nullable boolean columns, or call
one method such as `ta.hammer(bars)` for a Series. A match appears on the
last candle of the pattern. No later candle is required. Multiple patterns
can match the same candle.

```python
import pandas as pd
from breezex import IndicatorEngine

ta = IndicatorEngine()
bars = pd.DataFrame({
    "open": [20, 9, 9, 17],
    "high": [21, 10, 18, 18],
    "low": [9, 7, 9, 16],
    "close": [10, 8, 17, 17],
    "is_closed": [True, True, True, False],
})
flags = ta.detect_patterns(bars, completed_only=True)
print(flags[["MORNING_STAR", "BULLISH_ENGULFING", "DOJI"]])
```

Supply chronological open, high, low and close values. Missing OHLC or
insufficient history gives `pd.NA` for affected windows. Invalid price ranges
raise `ValidationError`. With `completed_only=True`, open candles are excluded
before detection and their output rows remain missing.

BreezeX uses the following fixed rules. Body means the absolute difference
between open and close. Range means high minus low. Wick lengths are measured
from the nearest body edge. A flat candle with zero range is neither a doji
nor a marubozu.

| Method | Recognition rule |
| --- | --- |
| `doji()` | Body at most 10% of range. |
| `hammer()` | Previous two closes fall. Body exceeds 10% of range, lower wick at least twice the body, upper wick at most 10% of range. |
| `inverted_hammer()` | Same falling context and body rule, with upper and lower wick requirements reversed. |
| `shooting_star()` | Inverted hammer shape after rising previous closes. |
| `bullish_engulfing()` | An up body contains the prior down body and is strictly larger. |
| `bearish_engulfing()` | A down body contains the prior up body and is strictly larger. |
| `morning_star()` | Down candle, small body at or below the first body's lower edge, then an up candle closing above the first body midpoint. |
| `evening_star()` | Up candle, small body at or above the first body's upper edge, then a down candle closing below the first body midpoint. |
| `marubozu()` | Each wick at most 5% of range, either direction. |
| `inside_bar()` | Strictly lower high and higher low than the previous candle. |

Morning and evening stars require first and last bodies of at least 50%
of their respective ranges. The middle body can be at most 30% of the first
body. These flags describe candle shapes and do not submit orders.

```bash
.venv/bin/python -B checks/check_patterns.py
.venv/bin/python -B -m unittest tests.test_patterns
```

### Support and resistance

Use chronological high and low columns for a single instrument. All five
methods accept positive integer `left` and `right` counts (both default to 2).

```python
import pandas as pd
from breezex import IndicatorEngine

ta = IndicatorEngine()
bars = pd.DataFrame({
    "high": [10, 11, 15, 12, 11, 10, 12, 14, 11, 10],
    "low": [7, 8, 9, 7, 6, 4, 8, 9, 6, 5],
})
levels = ta.get_support_resistance(bars, left=2, right=2)
print(bars.join(levels))
```

- `swing_high()` and `swing_low()` return a price only on the confirmation
  candle. A high must exceed every high on both sides and a low must be
  below every surrounding low. Ties do not qualify. In the example, row 2's
  high of 15 is first known as a swing at row 4.
- `get_support()` and `get_resistance()` return the latest confirmed swing
  low and high respectively. `get_support_resistance()` returns both as
  `SUPPORT` and `RESISTANCE`. A price crossing a level does not remove it.
  Each level persists across dates until replaced by a new swing of the
  same type. Missing high or low values clear both levels. Absent rows
  cannot be detected.
- With live data, use `completed_only=True` and supply `is_closed` or
  `is_complete` flags to keep an unfinished candle from confirming a swing.
  Excluded rows have missing output. By default all supplied candles count.

```bash
.venv/bin/python -B checks/check_levels.py
.venv/bin/python -B -m unittest tests.test_levels
```

### Price action and breakouts

`range_breakout(bars, period=20)` computes `RANGE_HIGH` and `RANGE_LOW` from
the previous 20 candles, excluding the current bar. A close strictly above
the high sets `BREAKOUT`. A close strictly below the low sets `BREAKDOWN`.
Touches and wick-only breaks are false. Consecutive new extremes can each
trigger a signal. The example uses two prior candles for a short demonstration.

```python
import pandas as pd
from breezex import IndicatorEngine

ta = IndicatorEngine()
bars = pd.DataFrame({
    "high": [10, 11, 13, 15, 14, 11],
    "low": [7, 8, 9, 10, 7, 5],
    "close": [9, 10, 11, 14, 9, 6],
})
result = ta.range_breakout(bars, period=2)
print(bars.join(result))

bars = bars.join(ta.get_support_resistance(bars, left=1, right=1))
bars["above_resistance"] = ta.is_breakout(bars, level="RESISTANCE")
bars["below_support"] = ta.is_breakdown(bars, level="SUPPORT")
```

- `is_breakout(bars, period=20)` and `is_breakdown(bars, period=20)` return
  individual range flags. The default is 20 if no level or period is supplied.
- Instead of a period, pass a fixed level such as `level=10` or a column
  name. Both closes are compared with the same threshold, using the previous
  row's value for a column. An upward cross goes from at or below to above,
  and a downward cross goes from at or above to below. Signals remain missing
  until the reference is available. In the example only resistance is confirmed.
- `higher_high()`, `higher_low()`, `lower_high()` and `lower_low()` compare
  the current high or low with its value `period` candles ago (default 1).
  These are strict candle comparisons. Equal values return false.
- Missing inputs or insufficient history give `pd.NA` flags. For live data,
  pass `completed_only=True` to both level and signal methods with completion
  flags. Otherwise the current running candle can change the result.

```bash
.venv/bin/python -B checks/check_price_action.py
.venv/bin/python -B -m unittest tests.test_price_action
```

### Multi-timeframe analysis

All four methods work locally on one instrument's intraday OHLC DataFrame.
Use historical candles with `include_quality=True` or a live candle snapshot.
The example uses a synthetic session and needs no credentials.

```python
import pandas as pd
from breezex import IndicatorEngine

ta = IndicatorEngine()
price = pd.Series(range(100, 475))
bars = pd.DataFrame({
    "timestamp": pd.date_range("2026-01-05 09:15", periods=375, freq="min"),
    "open": price, "high": price + 2, "low": price - 1,
    "close": price + 1, "volume": 100,
})
five = ta.resample_candles(bars, 5)
frames = ta.get_multi_timeframe_data(bars, [5, 15, 60, "DAY"])
results = ta.calculate_mtf_indicators(bars, [5, 15], {"ema": [9, 21], "rsi": [14]})
print(results[15][["candle_end", "EMA_9", "EMA_21", "RSI_14"]].tail(2))
trend = ta.get_mtf_trend(bars, [5, 15, 60])
print(trend.to_string())
```

- `resample_candles` returns one DataFrame. `get_multi_timeframe_data` returns
  a dictionary keyed by your timeframe labels. `calculate_mtf_indicators`
  applies the indicator mapping independently to each frame and returns the
  same dictionary structure.
- `get_mtf_trend` compares the latest fast and slow EMAs (defaults
  `fast_period=9`, `slow_period=21`). A higher fast EMA gives BULLISH, a
  lower one BEARISH, and equality NEUTRAL. INSUFFICIENT_DATA indicates that
  one or both averages are unavailable. Check each row's candle end because
  the latest complete bars can have different ages.
- The default `source_timeframe=1` means one minute. Set it explicitly for
  coarser input. Choose distinct multiples up to 375 minutes or `"DAY"`.
  Supply increasing candle opens in a timestamp column or DatetimeIndex.
  Naive timestamps use IST. Output times are naive IST.
- Buckets start at session open and end no later than session close. Use
  `segment="NFO"` for derivatives and supply `index_expiry` for index contracts.
  The default segment is NSE. Input dates determine which sessions are present.
  Unknown volume stays missing. Open interest uses the final source row.
- These methods default to `completed_only=True`. They exclude running bars,
  incomplete source windows and flagged partial candles before calculating
  indicators. Entirely absent buckets are omitted. No gaps are filled.
  Set `completed_only=False` to include provisional values and inspect
  `is_complete`, `source_count` and `expected_count`.
- In backtests, use a higher-timeframe value only at or after its
  `candle_end`. For example, the 09:15 fifteen-minute close first becomes
  available at 09:30. Joining on the opening timestamp would leak future data.

```bash
.venv/bin/python -B checks/check_multi_timeframe.py
.venv/bin/python -B -m unittest tests.test_multi_timeframe
```

### Live indicators

These four methods belong to the BreezeX client. Start a quote subscription
first. This example uses a dedicated client with configured credentials and
the WebSocket extra. It waits up to five minutes for a usable two-bar SMA.

```python
from threading import Event
import pandas as pd
from breezex import BreezeX

client = BreezeX()
ready = Event()

def on_sma(event):
    value = event["values"]["SMA"]
    if pd.notna(value):
        print(event["candle_end"], value)
        ready.set()

client.ws_connect(auto_reconnect=True)
try:
    client.ws_subscribe("NIFTY")
    handle = client.subscribe_indicator("NIFTY", "SMA", on_sma, timeframe=1, period=2)
    try:
        ready.wait(timeout=300)
        bars = client.get_live_indicator("NIFTY", "SMA", timeframe=1, period=2)
        print(bars[["timestamp", "close", "SMA"]].tail())
        latest = client.get_latest_indicator("NIFTY", "SMA", timeframe=1, period=2)
        print(latest)
    finally:
        client.unsubscribe_indicator(handle)
finally:
    client.ws_disconnect()
```

- Both read methods default to closed, nonpartial candles. Pass
  `completed_only=False` for a provisional snapshot including running and
  partial candles. No historical backfill occurs. A new session or restored
  connection starts a fresh candle book. Missing minutes can exclude bars.
- The latest event is `None` until an eligible candle exists. Events include
  `trading_symbol`, `indicator`, `timeframe_minutes`, `timestamp`, `candle_end`,
  `is_closed`, `is_partial` and a `values` dictionary keyed by output column.
  Values may be missing during warm-up. Check the candle end for freshness.
- Subscriptions notify on newly completed, nonpartial bars only. They skip
  already closed bars at registration. A background worker checks boundaries
  even without a new quote. Callbacks run serially per client, so keep them
  short. Check `get_tick_stats()` for callback errors and any indicator errors.
- Unsubscribing by handle leaves quotes active. Removing a quote room ends
  its indicator subscriptions. Automatic reconnection retains subscriptions
  while manual disconnect clears them. An in-flight callback can finish.

For an offline check with synthetic quotes and no credentials, run the following.

```bash
.venv/bin/python -B checks/check_live_indicators.py
.venv/bin/python -B -m unittest tests.test_live_candles
```

### Strategy signals

Build conditions from columns already present in one chronological DataFrame.
The four methods return a Series aligned to the original index. They never
place orders or manage positions. This example uses synthetic candles.

```python
import pandas as pd
from breezex import IndicatorEngine

ta = IndicatorEngine()
bars = pd.DataFrame({
    "close": [3, 2, 1, 2, 3, 2, 1, 4],
    "volume": [100, 100, 100, 100, 150, 100, 100, 200],
    "is_closed": [True] * 7 + [False],
})
data = ta.calculate_indicators(bars, {"sma": [2, 3]}, completed_only=True)
buy = [
    ("SMA_2", "crossover", "SMA_3"),
    {"OR": [("volume", ">", 120), ("close", ">", 3)]},
]
sell = ("SMA_2", "crossunder", "SMA_3")
data["SIGNAL"] = ta.generate_signal(data, buy, sell, completed_only=True)
print(data)

matched = ta.check_conditions(data, buy, completed_only=True)
buy_flags = ta.get_buy_signal(data, buy, completed_only=True)
sell_flags = ta.get_sell_signal(data, sell, completed_only=True)
```

Row 4 gives BUY and row 6 gives SELL. The last candle is still open and
has no signal. Apply `completed_only=True` to both indicator calculation
and rule evaluation when using completion flags.

| Method | Output |
| --- | --- |
| `check_conditions(data, conditions, logic="AND")` | Nullable boolean matches. Pass `logic="OR"` to accept any rule in a list. |
| `get_buy_signal(data, conditions)` | Independent boolean matches named `BUY_SIGNAL`. |
| `get_sell_signal(data, conditions)` | Independent boolean matches named `SELL_SIGNAL`. |
| `generate_signal(data, buy_conditions, sell_conditions)` | BUY or SELL for a single match, HOLD for neither, CONFLICT for both. An omitted side is false. Supply at least one side. |

**Rule syntax**

- Use a tuple like `("close", ">", "EMA_21")` or a mapping like
  `{"left": "RSI_14", "op": "<=", "right": 30}`. Strings identify columns
  case-insensitively. Use numbers for fixed thresholds.
- Supported operators are `>`, `>=`, `<`, `<=`, `==`, `!=`, `crossover` and
  `crossunder`. Ordinary comparisons can match consecutive candles.
  Crossings require a transition between two observations.
- Use a boolean column directly, such as `"HAMMER"`, or compare it with
  `True` or `False` using `==` or `!=`. Expression strings are never evaluated.
- Lists default to AND. Nest explicit `{"AND": [...]}` and `{"OR": [...]}`
  groups to combine rules. A false term settles AND and a true term settles
  OR. Otherwise missing inputs propagate as `pd.NA`. If either configured
  side remains unknown, the combined signal is missing.

```bash
.venv/bin/python -B checks/check_strategy_signals.py
.venv/bin/python -B -m unittest tests.test_strategy_signals
```

### Indicator caching

Each IndicatorEngine or BreezeX client starts with an in-memory cache of up
to 32 entries and 32 MiB of estimated pandas storage. No candle data is
written to disk by this cache. The bounds exclude Python overhead and
temporary calculation memory. Least recently used entries are evicted first.

```python
import pandas as pd
from breezex import IndicatorEngine

ta = IndicatorEngine()
bars = pd.DataFrame({"close": [100, 102, 101, 105]})
ta.ema(bars, 3)
ta.ema(bars, 3)                       # hit
bars.loc[4] = 108
ta.ema(bars, 3)                       # append-only update
bars.loc[1, "close"] = 103
ta.ema(bars, 3)                       # historical edit triggers recalculation
print(ta.get_indicator_cache_stats())
ta.clear_indicator_cache()
ta.configure_indicator_cache(max_entries=0)  # disable
ta.configure_indicator_cache()               # restore defaults
```

- Built-in calculations reuse a private snapshot per indicator, parameter
  set and supported frame metadata. Repeated requests compare prepared
  data and index values. Edits, truncation or changed completion flags
  that affect the prepared input invalidate reuse. Updating an excluded
  running candle leaves the closed subset unchanged.
- Append-only optimization covers EMA, WMA, Donchian channels, CHANGE,
  HL2, HLC3 and the four higher/lower high/low comparisons. EMA continues
  from the previous value when available. Other supported updates calculate
  a tail with sufficient history. All other indicators recalculate on append.
  Comparing snapshots and returning a full aligned result still scale with
  the input size.
- Built-in cache operations are serialized per engine. Custom callables
  always run directly. Empty frames, object-dtype columns and unsupported
  parameter or metadata types bypass reuse. Oversized entries are not stored.
  Use numeric columns and datetime timestamps for cacheable inputs.
- Both clearing and configuring reset statistics. Either limit set to zero
  disables caching. Run the offline benchmark on your machine to compare
  repeated calls against uncached calculations.

```bash
.venv/bin/python -B checks/check_indicator_cache.py
.venv/bin/python -B -m unittest tests.test_indicator_cache
```

### Custom indicators

```python
def candle_range(frame):
    return frame.high - frame.low

engine.register_indicator("RANGE_INR", candle_range, required_columns=["high", "low"])
print(engine.calculate_indicator(bars, "range_inr"))
```

Registrations belong to one engine or client. Pass trusted Python callables
that accept a copy of the candles with lowercase columns and return a Series
or DataFrame with the same index. Declare required numeric columns. The
default is `close`. Custom functions are responsible for avoiding future data.

```bash
python -B checks/check_indicators.py
python -B -m unittest tests.test_indicators tests.test_live_candles
```

## What's new in 0.8.0

Phase 7 adds portfolio accounting, risk controls, scheduled exits and trade
reports. See the [offline validation report](docs/VALIDATION_PHASE7.md) for
coverage and limitations. The risk controls are opt-in. The client must remain
running for scheduled actions. PAPER trading mode alone does not prevent
broker account reads. Use the offline checks below for a synthetic demonstration.

[Phase 7 • Advanced position management](#advanced-position-management) adds
mode-specific position snapshots, open positions and signed net quantities.
[Phase 7 • Holdings management](#holdings-management) adds NSE symbol filtering
and estimated market value for demat and simulated holdings.
[Phase 7 • Funds and available balance](#funds-and-available-balance) covers bank
balance, unallocated cash and estimated unblocked NSE and NFO allocations.
[Phase 7 • Margin calculation](#margin-calculation) adds single-order estimates
and unblocked cash estimates from the margin endpoint.
[Phase 7 • Real-time open P&L](#real-time-open-pnl) adds portfolio and
single-position snapshots using WebSocket prices or supplied marks.
[Phase 7 • Realized and unrealized P&L](#realized-and-unrealized-pnl) separates
closed gains and losses from the current value of open positions.
[Phase 7 • Charges and net P&L](#charges-and-net-pnl) adds an explicit fee
breakdown and net P&L after supplied costs.
[Phase 7 • Risk-based position sizing](#risk-based-position-sizing) calculates
whole units and lots from a capital budget and stop distance.
[Phase 7 • Capital allocation](#capital-allocation) reserves strategy budgets
separately for PAPER and LIVE, with optional local persistence.
[Phase 7 • Daily maximum loss](#daily-maximum-loss) adds an opt-in intraday
loss check before new orders and ordinary modifications.
[Phase 7 • Daily profit target](#daily-profit-target) adds a separate upper
threshold using the same intraday P&L snapshot.
[Phase 7 • Trade and position limits](#trade-and-position-limits) caps daily
order counts and simultaneous instruments across NSE and NFO.
[Phase 7 • Portfolio trailing P&L](#portfolio-trailing-pnl) raises a daily
profit floor as observed gross P&L climbs.
[Phase 7 • Automatic square-off and kill switch](#automatic-square-off-and-kill-switch)
adds a one-time IST timer, immediate entry lock and exit reconciliation.
[Phase 7 • Trade journal and performance](#trade-journal-and-performance)
reports individual fills and realized results by symbol, exchange or portfolio.

## What's new in 0.7.0

Phase 6 completes the [order management workflow](docs/PHASE6.md), including paper trading,
order tracking, stop-loss and target orders, trailing stops, position exits, batch cancellation
and real-time order updates.

The source tree now separates manual checks, automated tests, examples and guides.
Existing strategies still use `from breezex import BreezeX`.
The [0.7.0 validation](docs/VALIDATION_PHASE6.md) covered 338 offline tests, including
108 order management tests. Live broker execution was outside the offline test scope.

## Project layout

- [breezex/](breezex/) contains the installable library.
- [checks/](checks/) contains manual validation scripts. Some require credentials or live data.
- [tests/](tests/) contains automated offline tests.
- [examples/](examples/) contains runnable examples.
- [docs/](docs/) contains phase guides and validation reports.

## Offline validation

From the BreezeX directory with the environment active, run the full suite,
the integrated Phase 7 scenario or the Phase 6 order checks.

```bash
python -B -m unittest discover -s tests -t .
python -B checks/check_phase7.py
python -B -m unittest tests.test_orders tests.test_placement tests.test_order_updates tests.test_phase6
python -B checks/check_phase6.py
```

The lifecycle check uses synthetic prices and dummy credentials and blocks broker requests.

## Streaming and order safety

For optional WebSocket connections, live LTP, depth callbacks, in-memory caching, live candles, automatic reconnection and freshness monitoring see [Phase 5](docs/PHASE5.md).

Read [Phase 6](docs/PHASE6.md) before using place_order, place_stoploss_order, trailing_stoploss, place_target_order, modify_order, cancel_order, cancel_all_orders or get_order_status. An ambiguous outcome requires broker reconciliation.

For paper and live order callbacks see [order updates](docs/PHASE6.md#point-14--real-time-order-updates-in-0614).

For execution prices and trade records see [Phase 6 trade details](docs/PHASE6.md#point-7--execution-prices-and-trade-details-in-067).

Identical unkeyed order submissions within five seconds raise DuplicateOrderError.
Use one stable idempotency_key per placement signal for safe retries within the
same client. See [execution safety and limits](docs/PHASE6.md#point-13--duplicate-prevention-in-0613).

## Authentication

BreezeX talks directly to Breeze. MCP is optional. Creating a client loads credentials
locally and checks the public instrument cache. The first authenticated REST request or WebSocket connection logs in. Each client caches its own session.

```python
from breezex import BreezeX

tsl = BreezeX()
print(tsl.get_session_status())  # {"connected": True, "status": "active"}
```

Each call to `is_connected()` (boolean) or `get_session_status()` (dictionary)
makes a signed read-only NIFTY quote request. Avoid polling in a tight loop.
An explicit expiry returns `expired`. Other failures can return `authentication_failed`,
`network_error`, `rate_limited` or `request_failed`. A failed quote alone does
not establish that the session expired. Regular requests raise BreezeXError
subclasses including SessionExpiredError for explicit expiry.

By default BreezeX reads ~/.config/icici-breeze/credentials.json (plaintext, mode 600).
BREEZE_API_KEY, BREEZE_API_SECRET and BREEZE_SESSION_TOKEN override individual file
values. To bypass both sources, pass all three keyword arguments
`BreezeX(api_key=key, api_secret=secret, session_token=token)` from a secure source.
Missing or malformed configuration raises ConfigurationError at construction.

### Renew a login

Obtain a new login token in the [ICICI portal](https://api.icicidirect.com/apiuser/home).
Run `python -m breezex.renew` in the installed environment and paste the token
at the hidden prompt. This utility uses the existing file's key and secret,
checks the token with a signed request, then atomically replaces the shared file.
Recreate file-based clients and restart other consumers to reload the change.
Environment overrides must be updated separately. For a running client only,
`tsl.renew_session(token)` checks and switches the session in memory without
writing anything. Neither method automates the broker login.

## Handling exceptions

Import exceptions directly from `breezex`. Catch specific cases first.
All library exception classes inherit from `BreezeXError` and expose a stable
`status` string. Normal strategy methods raise errors. Session checks report
a status or boolean instead.

```python
from breezex import (BreezeX, BreezeXError, InvalidSymbolError,
                     MarketDataUnavailableError, SessionExpiredError)

try:
    price = BreezeX().get_ltp_data("NIFTY")["NIFTY"]
except InvalidSymbolError:
    print("Check the stock code or alias.")
except MarketDataUnavailableError:
    print("No price available. Skip this signal.")
except SessionExpiredError:
    print("Renew the login token.")
except BreezeXError as error:
    print(error.status)
```

| Exception | Meaning |
| --- | --- |
| InvalidSymbolError | Empty or malformed symbol, or recognizable broker rejection |
| InvalidExpiryError | Missing, malformed or unconfigured expiry |
| InvalidContractError | Invalid exchange, option side, strike or strike count |
| InvalidTimeframeError | Unsupported candle interval |
| InvalidDateRangeError | Invalid date range or order timestamps |
| MarketDataUnavailableError | Missing quote, LTP, option side, usable spot or explicit no-data rejection |
| InvalidResponseError | Malformed or unreadable broker records |
| IncompleteHistoryError | A candle batch reached the response limit |
| BrokerError | Unclassified rejection or parent of both response errors above |

Input exceptions inherit from ValidationError and ValueError. Missing market
data remains catchable as LookupError. A successful empty history still returns
an empty DataFrame. Expiry checks validate date format and configured indices.
Actual contract availability depends on Breeze. Unrecognized rejection text is
never echoed. Existing authentication, configuration, network and rate-limit
exceptions remain available.

## Logging

Logging is off by default. Configure it once per strategy process.

```python
from breezex import BreezeX, configure_logging, disable_logging

configure_logging(level="INFO", console=True, backup_count=7)
try:
    tsl = BreezeX()
    print(tsl.get_session_status())
finally:
    disable_logging()
```

The default file is `~/.breezex/logs/breezex.log`. Set `log_dir` to override
the directory. New files use mode 600 on POSIX. The first event after local
midnight rotates the file. Seven daily backups are retained by default.
Use a separate directory per process to avoid conflicting rotations.
Console output goes to stderr. Reconfiguring replaces only BreezeX handlers.

| Level | Events included in addition to higher severity levels |
| --- | --- |
| ERROR | Failed reads with normalized status |
| WARNING | Retry delays and local rate-limit waits |
| INFO | Completed reads with endpoint, process-local request ID, attempts and elapsed milliseconds |
| DEBUG | Individual attempts |

Login and data requests have separate IDs. Elapsed time includes retries and
rate-limit waits. Logs omit credentials, headers, parameters, payloads and raw
exception messages at all levels. A successful read indicates transport and
broker response success, before strategy-specific data processing.

## Request management

```python
from breezex import BreezeX

tsl = BreezeX(timeout=15, max_retries=2)  # defaults
```

The socket timeout applies to each blocking operation (above 0 and up to 300 seconds).
It is not an overall deadline. Each login or data request independently allows
0–5 extra attempts. The default retries temporary connection failures, timeouts,
incomplete reads and transient gateway failures after 0.5 and 1 second.
Set max_retries=0 to disable retries. Authentication, malformed successful
responses, broker input errors and rate-limit rejections are not retried.
HTTP 429 or 503 with a valid Retry-After blocks new attempts during that period
with RateLimitError. Calls are synchronous. Each attempt uses a fresh connection
and recalculates signatures where applicable.

The [Breeze API reference](https://api.icicidirect.com/breezeapi/documents/index.html)
lists 100 calls per minute and 5,000 per day. BreezeX shares one thread-safe budget
across all clients in the current process, including login attempts and retries.
Calls wait for a rolling 60-second slot. The rolling 24-hour ceiling raises
RateLimitError immediately. Counters reset on process restart and cannot see
other programs or processes. The broker can still reject requests.

Successful low-level endpoint wrappers return `{"data": ...}` with a list or
dictionary. High-level strategy methods retain their usual return types.
NetworkError reports exhausted transient failures. Session checks instead
return the status dictionaries described above.

## Market data

```python
from breezex import BreezeX

tsl = BreezeX()
prices = tsl.get_ltp_data(names=["NIFTY", "ICICIBANK"])
quote = tsl.get_quote("NIFTY")  # check ltt for freshness
bars = tsl.get_historical_data("NIFTY", "INDEX", "60")
daily = tsl.get_long_term_historical_data("NIFTY", "INDEX", "DAY", "2026-12-01", "2026-12-24")
expiry = 0  # nearest listed option
atm, chain = tsl.get_option_chain("NIFTY", "INDEX", expiry, 10)
call = tsl.get_quote("NIFTY", expiry=expiry, side="CE", strike=atm)
```

Use Breeze codes or supply a mapping via `BreezeX(symbols={"ICICIBANK": "ICIBAN"})`.
Numeric indices resolve automatically. To override raw requests and chains, use
`BreezeX(expiries={"NIFTY": ["2027-01-25"]})`. Index 0 selects its first entry.
For NFO history use the underlying code plus expiry and optional side and strike.
Generated symbols can also be used directly. See Phase 6 for placement limitations.
Chain rows align by strike. Missing fields remain NaN. ATM is the nearest returned strike to spot.
Quotes are sequential snapshots, one read per distinct contract. See [multi-symbol prices and Phase 3](docs/PHASE3.md) for pacing, missing prices and get_ltp_report.

History accepts inclusive YYYY-MM-DD dates. Intraday defaults to the last seven days plus today,
daily to the last 365 days plus today. Minute bars start at the scheduled session open
with a possible partial last bar. Timestamps are timezone-naive IST. NFO history uses
the segment close and the earlier expiry-day close for recognized index contracts.
History windows consult the calendar, including known special weekend sessions. See [coverage and recovery](docs/PHASE3.md#historical-range-retrieval).
Large ranges use sequential requests subject to the shared request budget.
Verify coverage before backtesting, especially on special sessions.
Account reads include get_positions(), get_holdings(), get_orderbook() for today's NSE orders
by default, get_funds() and get_margins(). Fields follow Breeze responses.

## Advanced position management

**Calling `get_positions()` without arguments reads the broker account even in PAPER mode.**
This preserves the original broker DataFrame for existing strategies. To get a
normalized snapshot including flat rows, specify `mode="PAPER"` or `mode="LIVE"`.

```python
from breezex import BreezeX

tsl = BreezeX()
print(tsl.get_positions(mode="PAPER"))  # All instruments with paper fills
print(tsl.get_open_positions())          # Nonzero positions in the current mode
print(tsl.get_net_quantity("RELIANCE", exchange="NSE"))
# Read broker positions without switching the client's trading mode
# print(tsl.get_open_positions(mode="LIVE", exchange="NFO"))
```

Both new helpers default to the current trading mode and accept an explicit
`mode` override. Use `exchange="NSE"` or `exchange="NFO"` to restrict a snapshot.
Normalized frames have columns `tradingsymbol`, `exchange`, `net_quantity`, `side`
(LONG, SHORT or FLAT) and `trading_mode`. Quantities are signed units, positive
for long and negative for short. Use the exact trading symbol from the frame,
including expiry, strike and option side where applicable. A missing symbol
returns zero, so check spelling before interpreting zero as a closed position.

Paper positions come from filled orders in this client only. Pending and
cancelled orders contribute nothing. LIVE reads use the broker snapshot and
the local instrument master. Flat rows appear only when reported. Unsupported
products, ambiguous contracts and duplicate rows can raise validation errors.
Use the raw broker view to inspect unresolved records.

Run the offline lifecycle check and focused tests from the project root.

```bash
python -B checks/check_positions.py
python -B -m unittest tests.test_positions
```

## Holdings management

**Both holdings methods default to the broker account, even when trading in PAPER mode.**
Use `mode="PAPER"` explicitly for simulated holdings. Reading holdings does not
change the trading mode or place orders.

```python
from breezex import BreezeX

tsl = BreezeX()
raw = tsl.get_holdings()                       # Original broker DataFrame
holdings = tsl.get_holdings(mode="LIVE")       # Normalized NSE holdings
one = tsl.get_holdings("RELIANCE")             # Filter by NSE trading symbol
total = tsl.get_holding_value()                # Estimated INR value using NSE quotes
value = tsl.get_holding_value("RELIANCE", prices={"RELIANCE": 1400})

# Use the same client that placed the paper orders
paper = tsl.get_holdings(mode="PAPER")
paper_value = tsl.get_holding_value("RELIANCE", mode="PAPER", prices={"RELIANCE": 1400})
```

Normalized rows contain `tradingsymbol`, `quantity` and `trading_mode`.
The [Breeze demat endpoint](https://api.icicidirect.com/breezeapi/documents/index.html)
provides total quantity and separate availability fields. Valuation multiplies
the total quantity by the price once, including blocked units. The result is
a market estimate in rupees rounded to two decimals. It does not indicate
sellable value, cost basis or profit.

LIVE uses the local NSE instrument master and fetches sequential last traded
prices unless you supply a complete price mapping. Quotes may be stale.
Supplying prices skips quotes but still reads broker quantities in LIVE.
A valid symbol with no holdings returns 0.0. Missing prices, unmapped securities
or ambiguous holdings raise errors to avoid reporting an incomplete total.
Inspect `get_holdings()` for the unmodified broker records.

PAPER uses positive net NSE fills in the current client and requires explicit
prices for valuation. It excludes shorts and derivatives and does not simulate
demat settlement or persist across restarts.

Run the standalone offline check and focused tests from the project root.

```bash
python -B checks/check_holdings.py
python -B -m unittest tests.test_holdings
```

## Funds and available balance

**The funds methods default to a read-only broker request even when order
execution is in PAPER mode.** Each call reads a fresh snapshot. Calls do not
switch trading modes, move money or place orders.

```python
from breezex import BreezeX

tsl = BreezeX()
bank = tsl.get_balance()
unallocated = tsl.get_available_funds()
equity = tsl.get_available_funds("NSE")
derivatives = tsl.get_available_funds("NFO")
```

The two helpers return INR floats rounded to the nearest paise. The original
`get_funds()` returns the raw [Breeze GetFunds response data](https://api.icicidirect.com/breezeapi/documents/index.html)
and may include sensitive account details.

| Call | Amount |
| --- | --- |
| `get_balance()` | Broker-reported `total_bank_balance` |
| `get_available_funds()` | Broker-reported `unallocated_balance` |
| `get_available_funds("NSE")` | Estimated `allocated_equity` minus `block_by_trade_equity`, floored at zero |
| `get_available_funds("NFO")` | Estimated `allocated_fno` minus `block_by_trade_fno`, floored at zero |

Unallocated cash is separate from segment allocations. The estimates do not
establish buying power or margin eligibility. Missing or invalid required
broker fields raise `InvalidResponseError` rather than silently returning zero.

For offline calculations, pass a simulated snapshot explicitly. Only the fields
needed for each calculation are required. Paper fills do not update this snapshot.

```python
paper = {
    "mode": "PAPER",
    "paper_funds": {
        "total_bank_balance": 100000,
        "unallocated_balance": 20000,
        "allocated_equity": 30000,
        "block_by_trade_equity": 5000,
        "allocated_fno": 50000,
        "block_by_trade_fno": "12500.53",
    },
}
print(tsl.get_balance(**paper))               # 100000.0
print(tsl.get_available_funds(**paper))       # 20000.0
print(tsl.get_available_funds("NFO", **paper))  # 37499.47
```

Run the offline check and tests from the project root.

```bash
python -B checks/check_funds.py
python -B -m unittest tests.test_funds
```

## Margin calculation

The margin helpers default to `mode="LIVE"` even if order execution is in PAPER
mode. They do not place orders, reserve funds or change execution mode.
Amounts are INR floats rounded to two decimals.

```python
from breezex import BreezeX

tsl = BreezeX()
available = tsl.get_available_margin("NFO")  # Broker read, NFO is the default
delivery = tsl.get_margin_required(
    "RELIANCE", exchange="NSE", transaction_type="BUY", quantity=10, price=1400,
)
```

- `get_available_margin("NSE")` and `get_available_margin("NFO")` estimate unblocked
  cash as `max(0, amount_allocated - block_by_trade)` from `get_margins(exchange)`.
  This excludes credit and collateral. Check the raw response for other limits.
  This estimate cannot establish order eligibility.
- NSE delivery buys use price times units locally, excluding fees. Delivery
  sells are unsupported because the calculation does not verify deliverable shares.
- For NFO, pass the exact listed trading symbol, a positive limit price and
  quantity in units. LIVE sends one leg to the [Breeze margin calculator](https://api.icicidirect.com/breezeapi/documents/index.html)
  and sums `span_margin_required` and `non_span_margin_required`. No existing
  portfolio or hedge legs are included in the request. Missing components
  raise an error. See the [official SDK examples](https://github.com/Idirect-Tech/Breeze-Python-SDK#margin_calculator).
- The order validator checks master freshness, tick size, lot size and expiry.
  When the client's execution mode is LIVE, its market-hours check also applies.

For a simulated snapshot, supply the relevant fields explicitly. A PAPER option
buy without a snapshot uses the premium (price times units). Futures and option
sells require supplied margin components. The following example uses synthetic
values. Replace the contract, lot size and price with current listed values.

```python
cash = tsl.get_available_margin("NFO", mode="PAPER", paper_margin={
    "amount_allocated": 50000, "block_by_trade": 12500,
})
required = tsl.get_margin_required(
    "NIFTY 29 DEC 2026 25000 PUT", exchange="NFO",
    transaction_type="SELL", quantity=65, price=100, mode="PAPER",
    paper_margin={"span_margin_required": 12500, "non_span_margin_required": 500},
)
```

Run the standalone check with a fixed synthetic master and the offline tests.

```bash
python -B checks/check_margins.py
python -B -m unittest tests.test_margins
```

## Real-time open PnL

`get_live_pnl()` returns gross unrealized P&L in INR across open positions.
`get_position_pnl(tradingsymbol)` limits the same calculation to one exact
trading symbol. Both default to the current trading mode and accept an
optional `exchange="NSE"` or `exchange="NFO"` filter. An empty selection
returns 0.0, including an absent or misspelled symbol.

Use the strategy client holding your paper fills or pass `mode="LIVE"` to
read broker positions. Connect and [subscribe to quotes](docs/PHASE5.md)
once for every open symbol, including dated derivatives. Call the helpers
again to refresh the snapshot.

```python
from breezex import MarketDataUnavailableError

# Example for an existing client with an open RELIANCE position
tsl.ws_connect()
tsl.ws_subscribe(["RELIANCE"])
# Run after quote ticks arrive
try:
    print(tsl.get_position_pnl("RELIANCE", max_age_seconds=5))
    print(tsl.get_live_pnl(exchange="NSE"))
except MarketDataUnavailableError:
    print("Waiting for fresh prices for all selected positions")
```

The cache age limit measures time since receipt, not the exchange trade time.
A missing or stale price blocks the entire result. No REST quote fallback is
performed. A LIVE calculation still reads broker positions once per call,
so avoid calling it for every tick. Position and price snapshots can differ
in time.

For deterministic calculations, supply positive prices for every selected
symbol. This bypasses the cache and its age check.

```python
print(tsl.get_position_pnl("RELIANCE", mode="PAPER", prices={"RELIANCE": 102}))
```

Each contribution is (last price − average entry price) × signed units.
Short quantities are negative. BreezeX rounds the total to paise. PAPER
uses actual simulated fills in execution order with weighted-average cost.
LIVE uses the [Breeze position](https://api.icicidirect.com/breezeapi/documents/index.html)
field `average_price`. The result excludes closed units, fees, taxes and
demat holdings. For example, five shares bought at ₹100 and marked at ₹102
show ₹10 open profit. After selling two shares, open profit is ₹6 at that mark.

```bash
python -B checks/check_pnl.py
python -B -m unittest tests.test_pnl
```

## Realized and unrealized PnL

Both methods return gross INR rounded to paise and default to the active trading
mode. Filter by exact trading symbol, exchange (`NSE` or `NFO`), or both.
Charges and taxes are excluded.

```python
# Use the same client that holds your paper orders.
closed = tsl.get_realized_pnl("RELIANCE", mode="PAPER")
open_gain = tsl.get_unrealized_pnl(
    "RELIANCE", mode="PAPER", prices={"RELIANCE": 102},
)
print(closed, open_gain)
```

For five shares bought at ₹100, selling two at ₹102 realizes ₹4. At the
same mark the remaining three shares show ₹6 unrealized. Selling those
three at ₹99 leaves ₹1 realized and ₹0 unrealized.

- `get_unrealized_pnl()` uses the same [open-position calculation](#real-time-open-pnl)
  as `get_live_pnl()`. It accepts `prices` or reads the WebSocket cache with a
  default receipt age limit of five seconds. Closed positions contribute zero.
- `get_realized_pnl()` needs no quotes. PAPER accumulates fills for the lifetime
  of this client, with no daily reset or persistence. Opposing fills realize
  only the closed units at weighted-average cost. A reversal starts a new
  position at the reversal fill price.
- LIVE reconstructs today's executions in IST using the [Breeze trade list and
  execution details](https://api.icicidirect.com/breezeapi/documents/index.html).
  The default assumes zero opening units. For carry positions, pass the signed
  opening quantity and average cost per unit for each symbol as shown below.

```python
# Example only, assuming 2 shares carried into today at ₹101 each.
closed = tsl.get_realized_pnl(
    "RELIANCE", exchange="NSE", mode="LIVE",
    opening_positions={"RELIANCE": (2, 101)},
)
```

LIVE reads one trade list per selected exchange, details for each matching
order, and current positions for reconciliation on traded segments. Avoid
calling this on each tick. The calculation rejects ambiguous execution order,
missing fills and quantity mismatches. A fill during the lookup can cause a
mismatch. Check recent trades and opening quantities before retrying.
Reconciliation cannot verify the supplied cost or detect entirely omitted
round trips. This is a trading estimate and excludes demat cost accounting.

```bash
python -B checks/check_realized_pnl.py
python -B -m unittest tests.test_realized_pnl
```

## Charges and net PnL

`BreezeX.calculate_charges()` works offline for one executed side. Supply
brokerage in rupees and rates in percentage points (0.02 means 0.02%).
Use the applicable instrument, side, date and [ICICI plan](https://www.icicidirect.com/calculators/brokerage-calculator).
The following numbers are synthetic test inputs.

```python
from breezex import BreezeX

fees = BreezeX.calculate_charges(
    transaction_type="BUY", quantity=100, price=100, brokerage=10,
    exchange_pct=0.02, sebi_pct=0.001, stt_pct=0,
    stamp_duty_pct=0.01, gst_pct=18, other_charges=0,
)
print(fees["total_charges"])  # 15.28 with the illustrative inputs
```

The estimate uses quantity in units times execution price (premium for traded
options). Enter the applicable STT rate for each side, including zero where
appropriate. Stamp duty applies only on buys in this model. GST is estimated
on brokerage, exchange fees and SEBI fees. Other charges are added as an
all-inclusive INR amount. Components round to paise. Broker-level aggregation,
caps, taxes on exercise, settlement charges and contract-note rounding can
differ. Avoid duplicating per-order brokerage across partial fills.

`get_net_pnl()` combines [realized and unrealized P&L](#realized-and-unrealized-pnl)
and subtracts `charges` once. Supply a nonnegative INR total for all executions
in the selected scope, or one calculator result if it covers the entire scope.
BreezeX does not automatically sum potentially overlapping broker cost fields.

```python
# Existing paper client, assuming total costs of INR 25.50 for this symbol
net = tsl.get_net_pnl("RELIANCE", mode="PAPER", charges=25.50,
                      prices={"RELIANCE": 102})
```

The same filters, opening positions and quote freshness rules apply as for
the gross methods. LIVE reads are sequential and can span a new execution.
PAPER costs should cover the current client's history. For LIVE use today's
charges and review the result against your contract note.

```bash
python -B checks/check_charges.py
python -B -m unittest tests.test_charges
```

## Risk-based position sizing

Both helpers run locally in PAPER and LIVE mode. They do not read balances,
reserve margin or place orders. Supply capital in INR and risk in percentage
points. For example, 1 means 1% of capital.

```python
# Use your existing BreezeX client
qty = tsl.calculate_quantity(
    capital=100000, risk_percent=1, entry_price=200, stop_loss=180,
    transaction_type="BUY",
)
print(qty)  # 50 units

# Illustrative 65-unit lot with a ₹5 stop distance
plan = dict(capital=100000, risk_percent=1, entry_price=100,
            stop_loss=95, lot_size=65)
print(tsl.calculate_lots(**plan))      # 3 lots
print(tsl.calculate_quantity(**plan))  # 195 units
```

The risk budget is capital × risk_percent / 100. Risk per unit is the absolute
entry-to-stop distance plus optional `cost_per_unit` (estimated round-trip
cost and slippage in INR per unit). Both methods round down to whole lots.
A result of zero means the budget cannot cover one unit or lot. Skip the
trade if the result is zero.

- With no lot or symbol, `calculate_quantity()` assumes one-unit increments.
  `calculate_lots()` requires a positive integer lot size or an exact NFO symbol.
- Instead of `lot_size`, pass `tradingsymbol` with a listed dated NFO symbol
  to check expiry, lot size and both price ticks using a fresh local master.
  `calculate_quantity()` also accepts listed NSE EQ symbols. Manual inputs
  bypass exchange checks.
- A lower stop implies BUY and a higher stop implies SELL. Pass
  `transaction_type` to reject a stop on the wrong side. Equal prices are invalid.
- This is a [stop-distance sizing calculation](https://www.cmegroup.com/education/courses/trade-and-risk-management/proper-position-size).
  Check cash, margin and order limits separately. Actual losses can exceed
  the estimate if execution differs from the stop price.

Run the offline example and focused tests from the project root.

```bash
python -B checks/check_sizing.py
python -B -m unittest tests.test_sizing
```

## Capital allocation

Use named reservations to divide a local INR budget among strategies. Here
“used” means reserved by strategy. These helpers do not read broker balances,
transfer funds, enforce order limits or adjust reservations after trades.

```python
# First reservation sets the budget for the active mode.
tsl.allocate_capital("breakout", 40000, total_capital=100000)
tsl.allocate_capital("swing", 25000)
print(tsl.get_used_capital())          # 65000.0
print(tsl.get_available_capital())     # 35000.0
qty = tsl.calculate_quantity(
    capital=tsl.get_used_capital("breakout"),
    risk_percent=1, entry_price=200, stop_loss=180,
)
print(qty)                              # 20 units
tsl.allocate_capital("swing", 0)        # Release the reservation
```

- Names ignore surrounding whitespace and case. Setting an amount replaces
  that strategy's previous reservation and returns the remaining budget.
  Amounts must be nonnegative and exact to paise. Zero releases a reservation.
- Set `total_capital` initially and only pass it again to change the overall
  budget. If reservations would exceed the budget, the entire update fails
  with `ValidationError`. Unknown strategies return zero used capital.
- Each method defaults to the active execution mode. Pass `mode="PAPER"` or
  `mode="LIVE"` explicitly to access a separate ledger without changing modes.
- By default the ledger exists only in this client. To persist reservations
  and coordinate local processes, use the same SQLite file in each client.
  Use a separate file per account. The file is local and contains unencrypted
  strategy names and amounts. Use a private directory outside the repository.

```python
from pathlib import Path
from breezex import BreezeX

tsl = BreezeX(capital_db=Path.home() / ".breezex-capital.sqlite3")
```

When sharing a file, give each strategy a distinct name. Reservations survive
restarts until changed or released. A storage error raises `BreezeXError`.

```bash
python -B checks/check_capital.py
python -B -m unittest tests.test_capital
```

## Daily maximum loss

`set_max_loss(amount)` configures a positive INR threshold for the active
mode. PAPER and LIVE have separate limits. An explicit `mode="LIVE"` sets
the live policy without enabling live trading. The guard is disabled until
configured. Setting a limit does not evaluate P&L or send orders.

```python
# Use the same strategy client that places the orders.
tsl.set_max_loss(3000, mode="PAPER")
status = tsl.check_max_loss(mode="PAPER")
if status["blocked"]:
    print("Daily loss limit reached")
else:
    print(status["pnl"])
```

The check adds today's gross realized and open P&L across NSE and NFO,
excluding fees and taxes. At or below −₹3,000 in this example, the client
locks new placements and ordinary modifications for the rest of the IST
calendar day. Changing the limit or recovering P&L does not unlock it.
The threshold remains configured the next day. A repeated check after a
breach returns `blocked=True` and `pnl=None` without revaluing the account.
An unconfigured loss limit returns `max_loss=None`. If a profit target is set,
both check methods report the shared lock and its reason.

**This is a placement guard, not continuous monitoring.** The client checks
before new placements (including target and stop-loss orders), ordinary
modifications and explicit `check_max_loss()` calls. It can miss losses
between checks. Existing orders can still fill. The guard never cancels
orders or squares off automatically. Cancellations, dedicated
`exit_position()` and `exit_all_positions()` remain available subject to their
normal checks. Use the dedicated exit methods after a breach.

- Start the day flat. Carry positions and unreconciled trades can prevent
  evaluation. LIVE reads today's executions and reconciles against broker
  positions. This can consume several API requests per check. Broker
  snapshots are sequential and may change during the check.
- Subscribe to WebSocket quotes for all open symbols. Missing or stale cached
  prices (over five seconds since receipt) block the attempted action with
  an exception. Supplying a paper execution price does not replace quotes.
  Retry only after resolving missing data. A failed evaluation is distinct
  from a confirmed daily lock.
- Default state lasts for this client. The optional [capital database](#capital-allocation)
  persists the threshold and breach date per mode across restarts. It does
  not persist paper fills or combine P&L across paper clients. Use one paper
  client per strategy portfolio and a separate database per account.

```bash
python -B checks/check_max_loss.py
python -B -m unittest tests.test_max_loss
```

## Daily profit target

Use a positive INR amount to set a gross profit target for the active mode.
The guard is opt-in. PAPER and LIVE have independent settings. Setting a
target does not change modes or evaluate P&L.

```python
tsl.set_max_profit(6000, mode="PAPER")
tsl.set_max_loss(3000, mode="PAPER")  # Optional lower threshold
status = tsl.check_max_profit(mode="PAPER")
if status["blocked"]:
    print("Daily lock triggered by", status["reason"])
else:
    print("Current gross P&L", status["pnl"])
```

Both checks evaluate all configured limits together. At ₹6,000 or more in
this example, the profit guard blocks new placements and ordinary order
modifications for the rest of the IST day. The loss guard blocks them at
−₹3,000 or below. A check reports `reason` as `"profit"`, `"loss"` or `None`.
After a lock, subsequent checks return `pnl=None` without recalculating.
The lock survives target changes and P&L reversals. The threshold remains
configured when the daily lock rolls over.

**An observed profit can fall after the lock.** Gross P&L includes unrealized
gains and excludes fees and taxes. This guard runs on explicit checks and
before placements and ordinary modifications. It does not monitor continuously,
cancel outstanding orders or realize profits. Pending orders can still fill.
Cancellations and dedicated exits remain available subject to their usual checks.

The [daily loss guard requirements](#daily-maximum-loss) also apply here,
including a flat start, fresh WebSocket prices for open positions, LIVE trade
reconciliation and optional persistence through `capital_db`. Missing data
can prevent order submission even when no daily lock has been recorded.

```bash
python -B checks/check_max_profit.py
python -B -m unittest tests.test_max_profit tests.test_max_loss
```

## Trade and position limits

Both caps are optional and default to the active mode. Each accepts a positive
integer. Configure PAPER and LIVE independently. Passing `mode="LIVE"` to a
setter does not enable live trading.

```python
tsl.set_trade_limits(max_trades=5, max_open_positions=2, mode="PAPER")
print(tsl.check_trade_limits(mode="PAPER"))
tsl.set_position_limits(max_open_positions=3, mode="PAPER")  # Keep daily cap
```

- **Daily trades** count orders across NSE and NFO for the IST calendar day.
  Each filled or partially filled order counts once. Pending orders reserve
  slots. Rejected and confirmed unfilled cancelled or expired orders release
  their slots. Uncertain cancelled quantities are counted conservatively.
  Keyed replays and modifications do not consume extra slots.
- **Open positions** count distinct exchange and trading symbol pairs, including
  pending orders. Multiple orders on the same contract share one position slot.
  Adding units can still increase risk. A carried position keeps its slot
  after the daily trade count resets.
- **Enforcement** occurs on ordinary placement, including stops and targets.
  A blocked order raises `ValidationError`. Dedicated exits and cancellations
  remain available. Filled exits count toward daily usage and can take it above
  the entry cap. Changing a cap never cancels existing orders or closes positions.
- **Status** includes `trades`, `max_trades`, `open_positions`, `max_open_positions`,
  `date` and `mode`. Unconfigured limits are `None`. Setting just `max_trades`
  preserves the existing position cap.
- **Scope** is this client's paper book or the LIVE account's reported daily
  order books and positions. LIVE snapshots are sequential. Pending broker
  updates, incomplete data and stale checks can prevent placement. Independent
  clients can race between broker reads and writes. Use one placement client
  for a shared strategy portfolio. Optional `capital_db` persists the settings,
  not paper orders or counts.

```bash
python -B checks/check_trade_limits.py
python -B -m unittest tests.test_trade_limits
```

## Portfolio trailing PnL

This opt-in guard tracks gross realized plus open P&L across NSE and NFO for
the IST day. It excludes charges. The default mode is the active trading mode.
PAPER and LIVE have separate settings. Configuring LIVE does not enable live orders.

```python
tsl.set_trailing_pnl(activate_at=3000, lock_profit=1500, trail_by=500, mode="PAPER")
# Repeat in your strategy loop after fresh quotes arrive.
status = tsl.check_trailing_pnl(mode="PAPER")
print(status["pnl"], status["trailing"], status["blocked"], status["reason"])
```

Use INR amounts with up to two decimal places. Activation and step must be
positive. The initial floor can be zero and must be below activation.
Every full step above activation raises the floor by one step. The floor
never falls during the day.

| Observed P&L | Highest observed since activation | Floor | New entries |
| ---: | ---: | ---: | --- |
| ₹2,900 | — | — | Allowed |
| ₹3,000 | ₹3,000 | ₹1,500 | Allowed |
| ₹3,500 | ₹3,500 | ₹2,000 | Allowed |
| ₹3,400 | ₹3,500 | ₹2,000 | Allowed |
| ₹2,000 | ₹3,500 | ₹2,000 | Blocked |

The nested `trailing` result contains the settings, `active`, `peak_pnl` and
`floor`. It is `None` if unconfigured. A reading at or below the active floor
locks new orders and ordinary amendments for the day with reason `"trailing"`.
Fixed daily limits take precedence if crossed at the same check. All three
guards share one snapshot. Subsequent locked checks return `pnl=None`.
Dedicated exits and cancellations remain available.

**No automatic sale or background monitoring occurs.** Checks run on explicit
daily guard calls and before ordinary placements and amendments. Peaks and
retracements between checks can be missed. Pending orders may still execute.
The floor cannot guarantee a realized profit. The [daily guard requirements](#daily-maximum-loss)
for fresh quotes, flat starts and LIVE reconciliation apply.

An active rule cannot be changed that day. Reapplying identical settings
preserves the peak. At the next IST date the settings remain and the peak,
floor and lock reset. Optional `capital_db` persists these settings and state.
Paper fills are in memory only. A restarted paper client with no fills can
therefore report zero P&L and trigger a previously active floor.

```bash
python -B checks/check_trailing_pnl.py
python -B -m unittest tests.test_trailing_pnl
```

## Automatic square-off and kill switch

Use the strategy client with the positions you intend to exit. The following
example assumes PAPER mode and an active quote subscription for every open
symbol. Calling the immediate switch replaces any pending timer.

```python
# Arm once for later today, then keep the process running.
due = tsl.set_auto_squareoff(time="15:15")
print(tsl.get_squareoff_status())
# tsl.cancel_auto_squareoff()  # Disarm before the timer fires
# report = tsl.kill_switch()   # Immediate PAPER intervention
```

- The schedule must be a future HH:MM in today's IST continuous session.
  Replacing the schedule, changing mode or renewing the session disarms the
  previous timer. Timers run in a daemon thread and do not survive shutdown.
  A callback outside the scheduled minute locks entries and reports
  `missed` without submitting late orders.
- The switch locks new placements and ordinary amendments first. It attempts
  to cancel pending orders placed by the current client/session, including
  protective orders, then attempts a separate limit exit per open position.
  It leaves cancellations and dedicated exits available. A failure can leave
  open exposure without its previous protective orders.
- PAPER can use fresh cached quotes or a `paper_prices` mapping of exact
  trading symbols to simulated prices. Supply `prices` for separate limits.
  Without a usable price an exit can remain unsubmitted or pending.
- **LIVE affects account positions, including positions opened elsewhere.**
  Both methods require active LIVE mode, `confirm_live=True` and an explicit
  `prices` mapping of exact trading symbols to limit prices. The map controls
  exit prices only. Cancellation still covers all current-session pending
  orders. Orders from other sessions are not cancelled. Missing or invalid
  limits, unresolved orders, or changing positions can prevent exits.
  Standing price limits may become stale before the timer fires.
- Inspect `get_squareoff_status()` after the scheduled run or the report
  returned by `kill_switch()`. Check `cancelled`, `submitted`, `pending`,
  `remaining` and `errors`. Only `verified_flat=True` indicates that
  reconciliation observed no pending orders or open positions and no
  execution errors. Broker reads are sequential. Independently reconcile
  any `review_required`, `missed` or `storage_error` result. No automatic
  retry occurs. Daily profit, loss and trailing locks do not fire this switch.
- The lock persists until explicitly reset. By default it is client-local.
  With `capital_db`, the mode lock is also stored in SQLite across restarts.
  Schedules and reports are in memory only. After checking positions and
  pending orders, use `tsl.reset_kill_switch(confirm=True)` in PAPER or add
  `confirm_live=True` in LIVE. This does not clear other risk limits.

Run the offline checks without a broker connection.

```bash
python -B checks/check_squareoff.py
python -B -m unittest tests.test_squareoff
```

## Trade journal and performance

Both methods default to the active mode. Use the same client that executed
your paper orders. Both support an optional exact trading symbol and an
exchange filter across NSE and NFO.

```python
journal = tsl.get_trade_report(mode="PAPER")
print(journal[["timestamp", "tradingsymbol", "event", "quantity",
               "execution_price", "closed_quantity", "net_quantity", "realized_pnl"]])
journal.to_csv("paper-journal.csv", index=False)  # Optional local export

summary = tsl.get_performance_summary(mode="PAPER")
print(summary)
# Supply total charges for the selected scope to calculate net realized P&L.
print(tsl.get_performance_summary("RELIANCE", exchange="NSE", mode="PAPER", charges=0.25))
```

The DataFrame is a new snapshot with one row per execution. Pending and
unfilled cancelled orders are excluded. Rows include the mode, exchange,
order and execution IDs, action, execution time and price, quantities,
weighted-average cost before and after the fill, and gross realized INR.
Events are OPEN, ADD, PARTIAL_EXIT, CLOSE or REVERSE. A reversal realizes
only the closed units and starts a new position with the remainder.

| Summary fields | Interpretation |
| --- | --- |
| `executions`, `closing_executions` | All fills and the subset that closed at least one unit |
| `wins`, `losses`, `breakeven`, `win_rate_pct` | Wins divided by closing executions, including breakeven fills in the denominator |
| `gross_profit`, `gross_loss`, `realized_pnl` | Gross gains, signed losses and their sum in INR |
| `average_pnl`, `best_trade`, `worst_trade` | Mean, maximum and minimum P&L per closing execution |
| `profit_factor` | Gross profit divided by absolute gross loss, undefined without losses |
| `max_drawdown` | Largest peak-to-trough fall in cumulative realized INR, starting at zero |
| `charges`, `net_realized_pnl` | Optional supplied costs and gross realized INR less those costs |

Undefined statistics and omitted charges appear as `None`. Each partial exit
counts separately, so the win rate measures closing fills rather than complete
round trips. Drawdown excludes open P&L, fees and intratrade price changes.

PAPER records fills in memory for the lifetime of this client. Export before
closing it. LIVE reconstructs today's IST executions on each call using the
[realized P&L reconciliation rules](#realized-and-unrealized-pnl). Pass
`opening_positions` for carried positions. Separate LIVE calls may observe
different fills. Protect exported files because they contain trading records.

```bash
python -B checks/check_journal.py
python -B -m unittest tests.test_journal
```

## Package layout

Strategies continue to use `from breezex import BreezeX`. The client combines
the following modules. Each method uses the calling client's session.

| Module | Responsibility |
| --- | --- |
| indicators, smoothing, trend, volatility_indicators, volume_indicators, advanced_indicators, patterns, levels, price_action, multi_timeframe, strategy_signals, indicator_cache | Indicator registry, smoothing, trend, volatility and volume calculations, batch validation |
| client | Client initialization, connectivity and renewal |
| authentication, config, renew | Session state, credential loading and renewal command |
| logger | Optional daily file rotation and console diagnostics |
| requests | Socket timeout policy, retries and rolling request budgets |
| api | Signed, read-only requests and endpoint wrappers |
| exceptions | Public errors and broker error translation |
| instruments | Symbol aliases, configured expiry lists and contract parameters |
| market_data, quotes | Quote snapshots, freshness, best prices and last trades |
| historical, history_ranges, history_cache, expired | Candle retrieval, coverage checks, caching, resampling and expired contract verification |
| contracts, expiry, pricing, symbol_mapper | Contract selection, expiry dates, strike ladders and tick sizes |
| instrument_master, instrument_cache, instrument_frame, trading_calendar | Downloads, daily refresh, instrument search and trading sessions |
| options, pcr, max_pain, volatility, greeks | Option chains, strike selection, PCR, Max Pain, implied volatility and Greeks |
| stream, stream_tokens, ticks, depth, live_candles, live_indicators | WebSocket subscriptions, token lookup, live prices, depth and candle formation |
| orders, placement, order_safety, exits | Order validation, placement, duplicate prevention and position exits |
| order_tracking, trades, order_updates | Order status, execution prices, trade records and callbacks |
| sizing | Risk-based units and lots |
| capital | Local strategy reservations and optional SQLite persistence |
| loss_guard | Intraday profit, loss and trailing P&L checks with daily lock state |
| trade_limits | Daily order caps and distinct position limits |
| squareoff | Scheduled limit exits, kill switch and reconciliation reports |
| journal | Execution history and realized performance statistics |
| charges | Per-side charge estimates and net P&L |
| pnl, realized, cost_basis | Open and realized P&L, execution reconciliation and weighted-average cost |
| portfolio, holdings | Positions, demat and simulated holdings, valuation, funds, margins and order book |

See [Phase 7 validation](docs/VALIDATION_PHASE7.md), [Phase 6 validation](docs/VALIDATION_PHASE6.md), [Phase 5 validation](docs/VALIDATION_PHASE5.md), [Phase 4 validation](docs/VALIDATION_PHASE4.md), [Phase 3 validation](docs/VALIDATION_PHASE3.md), [Phase 2 validation](docs/VALIDATION_PHASE2.md) and [Phase 1 validation](docs/VALIDATION.md) for checks and limitations.

## NSE symbol mapping

```python
from breezex import BreezeX

tsl = BreezeX()
print(tsl.get_stock_code("RELIANCE"))                 # RELIND
print(tsl.get_trading_symbol("RELIND"))              # RELIANCE
print(tsl.get_stock_code("HDFCBANK"))                 # HDFBAN
print(tsl.get_stock_code("HDFCBANK", series="W3"))    # HDFWA2 in this snapshot
print(tsl.get_ltp_data(["RELIANCE", "INFY"]))
bars = tsl.get_historical_data("RELIANCE", "NSE", "60")
```

The mapper uses ExchangeCode and ShortName for non-index NSE records.
It trims whitespace and ignores case. LTP results retain your original keys.
Custom aliases are direct broker codes. Plain names prefer aliases, then
NSE symbols, then known broker codes. NSE: forces an exchange lookup.
BREEZE: passes the code straight through without checking the master.
For example WELENT is both an NSE symbol and a broker code for WELENTRP.
Use BREEZE:WELENT for the latter, including when passing a code returned by
get_stock_code into another method. EQ takes priority over other series.
For ambiguous non-EQ symbols, select a series explicitly and use the resulting
code with BREEZE:. Reverse lookup returns the exchange symbol without the series.

Unknown plain names raise InvalidSymbolError in get_stock_code. Quote and history
methods still pass unrecognized plain names to the broker for compatibility.
Mapping does not guarantee that a contract is active or tradable. Run `python checks/check_symbols.py` for cached round trips,
or add `--live` to test five quotes and hourly RELIANCE history.

## Index symbol mapping

```python
from breezex import BreezeX

tsl = BreezeX()
print(tsl.get_stock_code("BANKNIFTY"))        # CNXBAN
print(tsl.get_trading_symbol("CNXBAN"))      # NIFTY BANK
prices = tsl.get_ltp_data(["BANKNIFTY", "FINNIFTY"])
bars = tsl.get_historical_data("MIDCPNIFTY", "INDEX", "DAY")
```

| Alias | Canonical master name | Verified Breeze code |
| --- | --- | --- |
| NIFTY | NIFTY 50 | NIFTY |
| BANKNIFTY | NIFTY BANK | CNXBAN |
| FINNIFTY | NIFTY FIN SERVICE | NIFFIN |
| MIDCPNIFTY | NIFTY MID SELECT | NIFSEL |
| NIFTYNXT50 | NIFTY NEXT 50 | NIFNEX |
| INDIAVIX | INDIA VIX | INDVIX |

Index names and codes come from the Token and ShortName fields of series 0.
Index lookups ignore whitespace and case. Custom aliases and exact equity
names take precedence. Use `INDEX:NIFTY AUTO` to explicitly select an index.
The shared placeholder SEM is ignored. Reverse lookup returns the master name.
The same mapping applies to option-chain underlyings where contracts exist.
The symbol generators below select expiries from the NFO master. Run `python checks/check_indices.py` to
check the local snapshot or add `--live` to check the six primary aliases
against quotes and daily history. Startup may refresh a stale cache.

## Instrument DataFrame and search

```python
from breezex import BreezeX

tsl = BreezeX()
df = tsl.instrument_df
print(df.shape, df.columns.tolist())
print(tsl.search_instrument("RELIANCE", exchange="NSE", series="EQ"))
futures = tsl.search_instrument("NIFTY", "NFO", instrument_type="FUTURE")
print(futures.sort_values("expiry"))
expiry = tsl.get_expiry_date("NIFTY")[0]
calls = tsl.search_instrument("NIFTY", "NFO", expiry=expiry, option_type="CE")
print(calls.sort_values("strike_price").head())
df.to_csv("instrument_master.csv", index=False)
```

The DataFrame is loaded on first use and rebuilt when the published cache changes.
Both interfaces return independent copies. Rows represent the entire source snapshot,
including inactive records. They do not guarantee tradability. Only NSE and NFO
are available. Missing files raise InvalidInstrumentMasterError.

| Columns | Meaning |
| --- | --- |
| trading_symbol, stock_code, underlying | Strategy symbol, Breeze short name and underlying |
| exchange, instrument_type | NSE or NFO and EQUITY, INDEX, CASH (other cash series), FUTURE or OPTION |
| expiry, strike_price, option_type | Pandas datetime, numeric strike and CE/PE where applicable |
| lot_size, tick_size | Master lot units and price increment in rupees. Unverified cash ticks are blank |
| token, series, company_name, exchange_code, instrument_name, isin | Source identifiers and attributes. Load CSV token as text to preserve leading zeros |

Six additional columns support existing strategy filters: SM_SYMBOL_NAME,
SEM_INSTRUMENT_NAME, SEM_EXM_EXCH_ID, SEM_EXPIRY_DATE, SEM_CUSTOM_SYMBOL and
SEM_LOT_UNITS. SEM_EXM_EXCH_ID is NSE for both segments. Use exchange to select NFO.
These aliases cover only the six fields listed above. The instrument master excludes MCX records.

Search is case insensitive and tries exact identifiers first. Use exact=False
to include substring matches across symbols and company names, or exact=True
to suppress partial matches. An empty query applies just the filters. Combine
exchange, instrument_type (including OPTIDX, FUTIDX, OPTSTK and FUTSTK), series,
expiry (date or YYYY-MM-DD), option_type, strike_price and limit. Use
get_expiry_date to resolve a numeric slot before searching. No match returns
an empty frame with the same columns. Sort explicitly for chronological results.

Run `python checks/check_instruments.py --all` to validate source identifiers,
contract metadata, symbols and temporary CSV round trips. Add
`--export instrument_master.csv` to retain a new file without overwriting an existing file.

## Strike ladders and price ticks

```python
from breezex import BreezeX

tsl = BreezeX()
expiry = tsl.get_expiry_date("NIFTY")[0]
strikes = tsl.get_available_strikes("NIFTY", expiry, option_type="CE")
gap = tsl.get_strike_interval("NIFTY", expiry, option_type="CE")
strike = tsl.get_nearest_strike("NIFTY", 25280, expiry, option_type="CE")
symbol = tsl.get_option_symbol("NIFTY", expiry, strike, "CE")
tick = tsl.get_tick_size(symbol)
rounded = tsl.round_to_tick_size("101.025", tick)
```

Prices and returned ticks are in rupees. Without a side, the sorted strike list
combines calls and puts. Pass CE/CALL or PE/PUT for a side-specific ladder.
The interval is the most common adjacent gap, with smaller gaps winning ties.
It is a summary only. Nearest strike searches actual listings, choosing the
lower strike on ties and the closest endpoint outside the range. Single-strike
ladders support nearest lookup but have no interval.

For NFO use an exact listed symbol or pass opt_fut="OPTION" or "FUTURE" with
an optional expiry. An expiry alone implies options. Bare cash indices have
no tradable tick. NFO TickSize is converted from paise to rupees. For EQ shares
with a matching stock future, get_tick_size("RELIANCE") uses that future's tick
under [NSE's stock futures rule](https://nsearchives.nseindia.com/content/circulars/FAOP67134.pdf).
The observed cash file reports 0.01 uniformly. When there is no matching stock
future the default raises MarketDataUnavailableError. Passing allow_unverified=True
permits the raw cash value for inspection. Confirm it independently before use.

Rounding uses decimal arithmetic and returns a float. Modes are nearest (half
up), down and up. Use decimal strings for exact input prices.
Run `python checks/check_pricing.py --all` to compare listed contracts and strike
ladders against the cached NFO master. This is a consistency check against the
source data, not an independent exchange reconciliation.

## NFO lot sizes

```python
from breezex import BreezeX

tsl = BreezeX()
nearest = tsl.get_lot_size("NIFTY")
next_future = tsl.get_lot_size("NIFTY", expiry=1, opt_fut="FUTURE")
symbol = tsl.get_future_script("RELIANCE", expiry=0)
units = tsl.get_lot_size(tradingsymbol=symbol)
quantity_for_two_lots = 2 * units
```

The return value is a positive integer number of units per NFO lot. An underlying
defaults to its nearest active option expiry. Use opt_fut="FUTURE" to select
the separate futures series. Expiry accepts a zero-based index, an ISO date
string or a date object. Lookup uses the current NFO master and the same rollover
rules as symbol generation, independently of manual raw-request slot overrides.

For a generated future or option symbol, pass it directly without a separate
expiry. This selects the exact contract even if other strikes have different
sizes. Ambiguous underlying lookups raise InvalidContractError. Invalid or
conflicting lot values for an exact contract raise InvalidInstrumentMasterError.
No cash-market lot or hardcoded fallback is substituted. Stale cache fallbacks
can contain older sizes. Check get_instrument_status() for source timestamps.

Run `python checks/check_lot_sizes.py` for examples, or add `--all` to compare
each unexpired contract with the LotSize column in the local NFO CSV.
This checks mapping consistency, not independent exchange confirmation.

## Automatic expiry detection

```python
from breezex import BreezeX

tsl = BreezeX()
dates = tsl.get_expiry_date(Underlying="NIFTY", opt_fut="OPTION")
futures = tsl.get_expiry_date("NIFTY", "FUTURE")
weekly = tsl.get_weekly_expiry("NIFTY")
monthly = tsl.get_monthly_expiry("BANKNIFTY", expiry=0)
days = tsl.get_days_to_expiry("NIFTY", expiry=0)
atm, chain = tsl.get_option_chain("NIFTY", "INDEX", expiry=0)
quote = tsl.get_quote("NIFTY", expiry=0, side="CE", strike=atm)
bars = tsl.get_historical_data("NIFTY", "NFO", "60", expiry=0)
```

The NFO master supplies the actual dates, including holiday shifts. get_expiry_date
returns sorted ISO strings for all active listed maturities. Weekly and monthly
helpers return one ISO string indexed within the filtered set. Monthly means a
listed futures date for the same underlying. Monthly options must share that date.
Weekly means NIFTY option dates in months covered by futures, excluding those
monthly dates. Longer dated options remain visible in the full list. Unsupported
weekly products and out-of-range indices raise InvalidExpiryError.

Zero selects the nearest active date and one selects the next. Option chains
default to zero. For quotes and history an expiry without a side selects futures.
Indices are resolved as of now in India, even for historical requests. They
advance at the scheduled NFO close for the expiring contract. Explicit ISO dates
remain fixed. get_days_to_expiry counts calendar days, including weekends, with
zero for an explicit same-day listed expiry. To keep a multi-call strategy on
one contract across rollover, capture an ISO date once and reuse it.

Lookup methods and symbol generators read the master directly. User-supplied
expiry lists override only raw requests and chains for the exact key, without
automatic rollover. Check cache freshness in long-running processes.
Run `python checks/check_expiries.py` or add `--live` for read-only checks.
See [NSE contract specifications](https://betanseapi.nseindia.com/static/products-services/equity-derivatives-contract-specifications)
and [calendar sources](docs/CALENDAR.md).

## Futures and options symbols

```python
from breezex import BreezeX

tsl = BreezeX()
future = tsl.get_future_script(underlying="NIFTY", expiry=0)
call = tsl.get_option_symbol(underlying="NIFTY", expiry=0, strike=25300, option_type="CE")
put = tsl.get_option_symbol("NIFTY", 0, 25300, "PE")
print(future, call, put)
print(tsl.get_ltp_data([future, call, put]))
bars = tsl.get_historical_data(call, "NFO", "5")
```

Choose a listed strike. Each generator uses its own ordered list of listed dates
for the underlying and product. Zero selects the nearest, one the next, or pass
a date or YYYY-MM-DD. Dates before today in India are excluded. Automatic indices roll after the scheduled expiry session closes. The master may lag trading changes. These generators ignore
manually configured expiry lists. Raw requests and option chains retain explicit slot overrides.

Generated examples are `NIFTY 29 DEC 2026 FUT` and
`NIFTY 29 DEC 2026 25300 CALL`. The parser also accepts CE, PE, CALL, PUT,
FUT, FUTURE and FUTURES. A yearless string like `NIFTY 29 DEC 25300 CE`
requires exactly one matching unexpired date. Keep the year when saving symbols.
Pass a generated symbol by itself without extra expiry, strike or side arguments.
For expired contracts use [get_expired_historical_data](docs/PHASE3.md#expired-derivatives) with a fully dated symbol or explicit contract fields
where broker data is available. Symbol generation is local after cache loading.

Run `python checks/check_contracts.py --strike 25300` with a listed strike.
Add `--live` to verify LTP and hourly history for all three symbols. Use
`--underlying`, `--expiry` and `--future-expiry` for other contracts.

## Trading calendar

See [calendar utilities and sources](docs/CALENDAR.md). Run `python checks/check_calendar.py` offline.

## Daily shared instrument cache

```python
from breezex import BreezeX

tsl = BreezeX()  # check on startup
info = tsl.get_instrument_status()  # local only
print(info["status"], info["fresh"], info["error"])
if info["available"]:
    print(info["nse"]["path"], info["nfo"]["path"])
# For a long-running process, call at the start of the next session
info = tsl.refresh_instruments(force=False)
# To bypass freshness and download immediately
# info = tsl.refresh_instruments()
```

The cache uses ~/.breezex/instruments/ or the client's `instrument_dir`.
Use `BreezeX(auto_refresh=False)` for offline initialization. The daily check
runs at client construction or on explicit request. There is no background timer.
A new cycle starts at 08:00 India time on scheduled trading days, including
special weekend sessions. Outside 2026–2027 only cache maintenance falls back
to a weekday schedule. A missing or damaged
cache triggers a download even before 08:00. Processes using the same local
directory serialize updates and recheck freshness inside the lock.

Status can be cached, stale, unavailable or fallback. Refresh also returns
refreshed on successful download. Fresh means checked in this cycle. Inspect
each segment's archive_timestamp for the actual file date. New snapshots
have SHA-256 checksums. Older snapshots use CSV schema and row-count checks.
A failed refresh returns a valid fallback with an error code if possible.
Without usable files initialization still allows account and quote requests,
while explicit refresh raises InstrumentMasterError. Status reads never download.
Each successful refresh retains the previous snapshot on disk.

## Instrument master download

Run `python examples/download_master.py` or use the public download function. No account
credentials are sent. The source is ICICI's [Security Master ZIP](https://directlink.icicidirect.com/NewSecurityMaster/SecurityMaster.zip).

```python
from breezex import download_instrument_master

info = download_instrument_master()
print(info["nse"]["path"], info["nfo"]["rows"])
```

An existing client can call `tsl.download_instrument_master()` with its own
timeout and retry policy. Either entry point accepts `directory=...`.
Each explicit download call downloads a new snapshot. Symbol lookups pick up newly published mappings on the next call. The default location is ~/.breezex/instruments/.
Read metadata.json once for paths to both CSVs, record counts, download time
in UTC and unzoned ZIP timestamps. The timestamp of the download does not
establish the trading date of the records.

Only NSEScripMaster.txt and FONSEScripMaster.txt are read. The downloader checks
ZIP integrity, file sizes, required columns, row widths and nonempty identifiers.
It writes UTF-8 CSVs retaining source field names and units. Read as strings
to preserve text tokens and leading zeros. A failed update raises
InstrumentMasterError and leaves the last published metadata and files intact.
Successful downloads retain previous snapshots until manually removed.

See [advanced quotes and data freshness](docs/PHASE3.md#advanced-quotes-and-data-freshness) for single quotes, DataFrames and strict freshness checks.

See [market depth](docs/PHASE3.md#market-depth) for best bids, offers and quantities.

See [timeframes and candle accuracy](docs/PHASE3.md#timeframes-and-candle-accuracy) for completed_only, include_quality and source intervals.

Enable [persistent historical caching](docs/PHASE3.md#historical-caching) with `use_cache=True` on either history method. Use `refresh_cache=True` for broker corrections.

See [Phase 4](docs/PHASE4.md) for option chains, strike selection, put-call ratios, Max Pain, implied volatility and Greeks.
