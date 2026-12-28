# BreezeX 0.7.0 • Phase 6 validation • 28 December 2026

Offline order management and mocked broker integration passed on macOS
with Python 3.15.3, pandas 3.1.2 and python-socketio 5.20.0.
No live broker account reads, subscriptions or order writes were used.
Package installation used network access for build dependencies.

| Check | Result |
| --- | --- |
| Full source suite | 338 passed |
| Wheel installed in a clean virtual environment | 338 passed |
| Phase 6 focused suite, included in the full suite | 108 passed |
| Individual offline examples | 14 passed |
| Read-only MCP regressions | 3 passed after route isolation |
| Wheel integrity | 42 Python modules matched source bytes and SHA-256 verified |
| Dependency checks | Clean wheel and dedicated editable installation passed |

The combined paper scenario used a temporary master and dummy credentials.
It checked validation, LIVE confirmation rejection, duplicate prevention,
entry placement, amendment and fill. It then created a target and stop,
trailed the stop, checked exit conflict detection and cancelled both orders.
Two exits closed five simulated units. Three fills reconciled to zero net
units, nine callbacks arrived in order and the subscription stopped cleanly.

The first MCP regression run exposed a mismatch between the standalone read
endpoint list and the client trade-history route. The client now accesses
trades through an explicit BreezeX session. The nine standalone MCP read
routes remain unchanged. The new regression covers both paths.

## Repeat from the source directory

```sh
python -B checks/check_phase6.py
python -B -m unittest tests.test_orders tests.test_placement tests.test_order_updates tests.test_phase6
python -B -m unittest
```

The combined runner requires no daily cache. Separate examples use the fresh
instrument master where applicable. The wheel contains the library. The source
archive also includes the runner, fixtures and test modules.

## Remaining limits

Broker responses and order notifications were simulated. Actual broker
acceptance, exchange fills, cancellation races, account permissions, trade
history, notification delivery and sustained live operation are unverified.
The simulator does not model partial fills, queue priority or available
liquidity. Duplicate protection is client-local. Independent stops and targets
remain active until explicitly cancelled or otherwise closed. A successful
submission alone does not establish that a position has closed. Other Python
versions and operating systems have not been validated in this run.
