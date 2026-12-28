# BreezeX 0.6.0 streaming validation • 27 December 2026

The source environment used Python 3.15.3, pandas 3.1.2 and python-socketio
5.20.0 on macOS. Other operating systems and Python versions remain untested.

| Check | Result |
| --- | --- |
| Full unittest discovery from source | 230 passed |
| Same tests with the wheel imported from a clean virtual environment | 230 passed |
| MCP regression suite | 3 passed |
| Public client smoke test including WebSocket | 79 passed, 0 failed, 5 private account checks skipped |
| Instrument master comparison | Six quote and four depth identifiers matched |
| Archive integrity | All 35 Python modules matched source bytes and the SHA-256 check passed |
| Dependency checks | Passed for the clean wheel and editable installation |

## Delivery evidence

The Sunday evening test opened an authenticated connection, requested NIFTY
and RELIANCE quotes plus RELIANCE depth, checked duplicate joins, interrupted
the local transport and verified a replacement connection with the same
locally requested rooms. Selective unsubscribe, cache cleanup and explicit
disconnect passed. Neither four-second observation received packets. Local
joins alone cannot establish broker acceptance or delivery.

The integration tests replayed simulated quote and depth packets through
the socket handlers on both connections. They checked callbacks, local
receipt freshness, cached prices, book rows and NIFTY candle consistency.
A second run left the replacement socket silent and confirmed all four
delivery checks remained unverified. The full client smoke test accepts
bounded timeouts and empty candle frames. It simulates session renewal.

## Repeat during an active NSE session

From BreezeX with the dedicated environment activated, run

```sh
python checks/check_phase5.py --seconds 30 --require-data
```

This requires callbacks and fresh local cache reads for both quotes and
RELIANCE depth, plus a NIFTY candle, before and after recovery. Incomplete
coverage exits nonzero. Receipt freshness uses the default five-second limit.
The test does not compare candles against a historical source, check every
depth level against the exchange, or measure sustained performance.

## Repeat other checks

```sh
python -B -m unittest
python checks/check_stream_tokens.py
python checks/check_phase5.py
python checks/check_breezex.py --websocket --skip-accounts
(cd dist && shasum -a 256 -c breezex-0.6.0-py3-none-any.whl.sha256)
```

The client and streaming checks use the configured Breeze session. No orders
are submitted. The local instrument comparison needs a fresh master.
