# BreezeX 0.2.0 validation • 27 December 2026

The standalone wheel installed into a fresh Python 3.15.3 environment with pandas
3.1.2. Dependency checks passed. All 29 offline tests passed against both source
and the installed package. Three MCP compatibility tests passed against the source.
Other supported Python versions were not tested.

The installed package authenticated and retrieved both ICICIBANK and NIFTY
quotes in separate calls spaced two seconds apart. Back-to-back requests in
the combined quote test repeatedly returned a rate-limit error. The validation
script spaces the calls. Library pacing is unchanged. Handle RateLimitError
in strategies and avoid tight polling. The broker can throttle before the
local process budget is exhausted.

The completed 24 December NSE session returned 75 five-minute, seven hourly
and one daily NIFTY candle. Recent history and the 29 December NIFTY option
chain passed structural checks. Quotes and candles were not reconciled against
an independent feed. Funds, margins, positions, holdings and order book passed
response-type checks in a separate live run. No balances or holdings were
recorded. Empty order windows reporting successful HTTP and broker status
with a null payload and a no-data message now return an empty DataFrame.
The library remains read-only.

To repeat from this directory with the package installed, substitute a completed
regular session and an active expiry. Omit --accounts to skip private reads.

```sh
python -I checks/validate_live.py --session-date 2026-12-24 --expiry 2026-12-29 --accounts
```

Wheel SHA-256
`095d7b35d39fdfcba3d90a7e82953bdac299b3364d7f6fa97ae1915b8aebbe0f`
