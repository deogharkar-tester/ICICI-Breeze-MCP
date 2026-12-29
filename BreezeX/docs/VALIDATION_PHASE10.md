# BreezeX Phase 10 validation

This covers the strategy automation source checkout. The existing 0.10.0
release artifacts predate Phase 10. Validation used Python 3.12.16, pandas
3.1.2 and the WebSocket extra.

## Reproduce the checks

Run from the BreezeX directory with an editable installation.

```bash
.venv/bin/python -B checks/check_phase10.py
.venv/bin/python -B -m unittest discover -s tests -t . -p 'test_strategy*.py' -q
.venv/bin/python -B -m unittest tests.test_phase10 -q
.venv/bin/python -B -m unittest discover -s tests -t . -q
```

The runner starts 25 offline demonstrations in separate processes with
temporary working directories. The full suite includes 275 strategy tests
and four cross-feature tests, for 1,057 tests across the library.

| Scenario | Expected outcome |
| --- | --- |
| PAPER loss limit | A two-unit entry at 105 exits at 100. The ₹10 loss blocks re-entry. Alerts, journal, position and dashboard agree. |
| Callback failure after entry | Restore preserves the fill, error and candle claim. Polling the same candle creates no second order. |
| Simulated LIVE recovery | A missed partial fill is counted once. A conflicting broker quantity blocks the exit and the restored strategy stays disarmed. |
| Serial and parallel polling | Switching runners on the same candle skips the duplicate. The next exit brings the PAPER position to zero. |

## Package verification

Stage a clean copy outside the checkout, build a source archive and build
the wheel from that archive. Check both descriptions with `twine check --strict`.
Compare installed Python files against the checkout. Run checks from a separate
directory with the wheel installation first on the import path. Keep temporary
artifacts separate from published packages.

## Scope

The checks use simulated quotes, broker responses and WebSocket connections.
They do not validate live credentials, exchange connectivity, broker latency,
real fills or behavior during an actual outage. No LIVE orders are required.
