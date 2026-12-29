# BreezeX 0.8.0 • Phase 7 validation

The offline suite uses simulated orders, dummy credentials, local fixtures
and mocked broker data. Tests ran on Python 3.15.3 with pandas 3.1.2 and
python-socketio 5.20.0. Other supported Python versions were not tested.

| Scope | Result |
| --- | --- |
| Phase 7 unit and integration tests | 129 passed |
| Complete source suite | 467 passed |
| Individual Phase 7 offline checks | 15 passed |
| Integrated Phase 7 lifecycle | Passed |
| Read-only MCP regressions | 3 passed |
| Installed wheel and extracted source archive | 467 tests passed on each |
| Wheel contents | 53 library modules matched source bytes |
| Earlier 0.7.0 wheel and archive | Existing SHA-256 checks passed |

## Repeat from the BreezeX project directory

Activate the project environment with the WebSocket extra installed.

```bash
python -B checks/check_phase7.py
python -B -m unittest discover -s tests -t .
(cd dist && shasum -a 256 -c breezex-0.8.0*.sha256)
```

The integrated check uses a temporary SQLite file, instrument master, clock,
timer and quotes. It blocks network connections and broker writes. A simulated
strategy reserves capital, sizes ten shares, checks margin, enters at INR 100,
cancels a pending order and exits five shares at INR 104. The observed profit
floor blocks a new order. A simulated scheduled exit closes the remaining
five shares at INR 101. The journal and P&L methods agree on INR 25 gross
and INR 22 after INR 3 of illustrative charges. A fresh client restores the
limits, allocation and locks without inheriting the earlier paper fills.

## Distribution checks

The source archive includes checks, tests, examples and documentation.
The wheel includes the library and distribution metadata. The isolated
wheel environment reused local dependency files and installed the wheel
offline. The package tests use the same Python interpreter version as source
validation. Checksum sidecars cover the local release artifacts.

## Operational limits

No live account, real subscription, exchange execution, production timer or
broker contract note was exercised. LIVE reads and writes use mocked responses.
Intraday P&L guards require a flat start, reconciled trades and fresh prices.
They evaluate on checks and order actions. They do not continuously monitor
or automatically liquidate positions. The one-shot timer requires a running
process. Review pending orders and remaining exposure after square-off.
SQLite persists selected settings and locks. Paper fills, reports and timers
are client-local. See the [main guide](../README.md) for details.
