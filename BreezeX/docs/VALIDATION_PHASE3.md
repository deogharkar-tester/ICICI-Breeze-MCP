# BreezeX 0.4.0 validation • 27 December 2026

The release wheel is local to the BreezeX project. Validation used macOS ARM64,
Python 3.15.3, pandas 3.1.2 and NumPy 2.5.5. Other supported platforms and
dependency versions remain untested. The shared MCP installation was left unchanged.

## Release checks

| Check | Result |
| --- | --- |
| Source unit tests | 136 passed |
| Installed wheel unit tests | 136 passed in a new virtual environment |
| MCP regression tests | 3 passed |
| Dependency check | No broken requirements |
| Archive integrity | All 26 Python modules matched the source byte for byte |
| Combined client check | 43 passed, 0 failed, 0 skipped |

The combined client check used 24 December 2026 for regular-session history.
It covered all public client methods and the instrument DataFrame property.
Renewal used a simulated response. The five private account reads checked
response types only. No orders were sent or credentials changed.

## Reproduce from the BreezeX directory

Use a fresh virtual environment for the release wheel. The isolated flag
ensures scripts load the installed library. The last two commands use the
configured broker credentials and consume API requests.

```bash
(cd dist && shasum -a 256 -c breezex-0.4.0-py3-none-any.whl.sha256)
python3 -m venv .venv-release
.venv-release/bin/python -m pip install dist/breezex-0.4.0-py3-none-any.whl
.venv-release/bin/python -m pip check
.venv-release/bin/python -IB -m unittest
.venv-release/bin/python -IB checks/check_breezex.py --session-date 2026-12-24
.venv-release/bin/python -IB checks/check_phase3.py
```

For a wheel-only unit test, copy the test modules to a temporary directory
as in the validation run. Discovery from the project root can put local
sources on the import path.

```bash
tests=$(mktemp -d)
cp -R tests checks "$tests/"
.venv-release/bin/python -IB -m unittest discover -s "$tests/tests" -t "$tests"
```

## Interpretation

- After-hours snapshots establish connectivity and field handling. Open-session
  timing, expiry cutoffs and interrupted downloads were also tested with fixtures.
- Quote age measures the time since the last trade. The REST depth method
  supplies Level 1. Requested levels 2–5 remain explicitly unsupported.
- Historical coverage follows the bundled calendar. Outside supported years,
  the weekday fallback can miss exceptional sessions. Thin contracts can have gaps.
- Caching is opt-in. Force a refresh to pick up corrections to old sessions.
  Expired contract availability depends on broker retention.
- For options, examples, and error handling see [the Phase 3 guide](PHASE3.md).

## Phase 3 broker checks • 7 of 7 passed

| Check | Installed wheel result |
| --- | --- |
| Multi-symbol prices | Alias equality, distinct input keys and isolated invalid symbol passed |
| Advanced quotes | All four snapshots carried timestamps and reported a closed market |
| REST depth | RELIANCE ask only, NIFTY index unavailable, future and call two-sided |
| Historical ranges | 22–24 December 2026 yielded 1,125 one-minute, 225 five-minute and 3 daily NIFTY candles. Removed 375 matching overlaps with no scheduled gaps |
| Timeframes | All 54 seven-minute, 25 fifteen-minute, 13 thirty-minute and 7 hourly NIFTY candles matched independent slices of one-minute OHLCV on 24 December |
| Cache | A new client reused 150 source candles with zero history calls. Extension fetched one day. Forced refresh reproduced the result |
| Expired derivatives | Nine expiry-day requests across one-minute, five-minute and daily intervals returned open interest and no scheduled gaps for the November future and December call and put in the guide |
