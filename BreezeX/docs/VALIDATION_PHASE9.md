# BreezeX 0.10.0 • Phase 9 validation

This local build adds offline backtesting. Validation used Python 3.15.3
and pandas 3.1.2 with the project WebSocket extra for the full regression suite.

## Reproduce the checks

From the BreezeX project directory, run the following commands.

```bash
.venv/bin/python -B checks/check_phase9.py
.venv/bin/python -B -m unittest discover -s tests -t . -p 'test_backtest*.py' -q
.venv/bin/python -B -m unittest tests.test_phase9 -q
.venv/bin/python -B -m unittest discover -s tests -t . -q
(cd dist && shasum -a 256 -c breezex-0.10.0*.sha256)
```

The first command runs all 19 feature demonstrations in child processes
and checks the generated dashboard. The full suite includes 193 individual
backtesting tests and four additional cross-feature tests.

| Area | Acceptance checks |
| --- | --- |
| Replay | A 65-bar prefix matches an independent truncated replay. Rewinding the original snapshot reproduces the complete batch result and costs. |
| Execution | Short option expiry uses the correct side and lot size. The independently calculated ₹66.75 net result includes slippage and both brokerage charges. |
| Validation | Three held-out windows reconcile with the pooled closed-trade simulation and daily equity. Network connections are blocked in this integration test. |
| Portfolio | Two synthetic strategies and idle cash produce ₹10,076 in closing equity. The dashboard and ZIP trade log reconcile with the combined ledger. |
| Parallelism | Sequential, thread and process runs agree on ranked trials, winning results and execution records. |

## Packaging

The local verification builds a source archive in a staging directory and
builds the wheel from that extracted archive. It compares package files
with the checkout and tests the checkout, unpacked source and installed
wheel separately. The 784-test suite includes earlier phases. The wheel
contains the library and package metadata. Checks, tests, documentation
and examples are included in the source archive.

## Limits

Synthetic and mocked data exercise software behavior. These checks cannot
establish market profitability, actual broker fills, live margin treatment
or support across all Python and pandas versions. No broker access or
package publication is needed. See the [main guide](../README.md) for
timing, fee, portfolio and risk assumptions.
