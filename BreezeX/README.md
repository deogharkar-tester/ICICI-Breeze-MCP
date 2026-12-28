# BreezeX 0.7.0

BreezeX is an independent, unofficial Python client for the ICICI Direct Breeze API.
**PAPER is the default. LIVE can place, modify and cancel real orders and submit position exits.** Use your own credentials and review
[ICICI Direct's restrictions on third-party trading integrations](https://www.icicidirect.com/faqs/fno/how-can-i-use-a-third-party-platform-to-trade-via-breeze-api)
before use. Never share your API secret or session token.

## What's new in 0.7.0

Phase 6 completes the [order management workflow](docs/PHASE6.md), including paper trading,
order tracking, stop-loss and target orders, trailing stops, position exits, batch cancellation
and real-time order updates.

The source tree now separates manual checks, automated tests, examples and guides.
Existing strategies still use `from breezex import BreezeX`.
The latest [validation](docs/VALIDATION_PHASE6.md) covered 338 offline tests, including
108 order management tests. Live broker execution was outside the offline test scope.

## Quick start

From the BreezeX directory, use Python 3.11 or newer. Skip the first command if
you already have a virtual environment.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[websocket]'
```

For REST only, install with `python -m pip install -e .` instead.
After [configuring credentials](#authentication), run `python examples/example.py`
for a read-only demo.

## Project layout

- [breezex/](breezex/) contains the installable library.
- [checks/](checks/) contains manual validation scripts. Some require credentials or live data.
- [tests/](tests/) contains automated offline tests.
- [examples/](examples/) contains runnable examples.
- [docs/](docs/) contains phase guides and validation reports.

## Offline validation

From the BreezeX directory with the environment active, run the full suite,
the focused order tests or the standalone paper order lifecycle check.

```bash
python -B -m unittest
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

## Package layout

Strategies continue to use `from breezex import BreezeX`. The client combines
the following modules. Each method uses the calling client's session.

| Module | Responsibility |
| --- | --- |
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
| stream, stream_tokens, ticks, depth, live_candles | WebSocket subscriptions, token lookup, live prices, depth and candle formation |
| orders, placement, order_safety, exits | Order validation, placement, duplicate prevention and position exits |
| order_tracking, trades, order_updates | Order status, execution prices, trade records and callbacks |
| portfolio | Positions, holdings, funds, margins and order book |

See [Phase 6 validation](docs/VALIDATION_PHASE6.md), [Phase 5 validation](docs/VALIDATION_PHASE5.md), [Phase 4 validation](docs/VALIDATION_PHASE4.md), [Phase 3 validation](docs/VALIDATION_PHASE3.md), [Phase 2 validation](docs/VALIDATION_PHASE2.md) and [Phase 1 validation](docs/VALIDATION.md) for checks and limitations.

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
Full Dhan schema compatibility and MCX records are outside this release.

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
