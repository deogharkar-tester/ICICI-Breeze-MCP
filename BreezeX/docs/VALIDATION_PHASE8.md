# BreezeX 0.9.0 • Phase 8 validation

The offline source suite passed 587 tests under Python 3.15.3, pandas 3.1.2
and python-socketio 5.20.0. All 16 Phase 8 check scripts passed.

| Area | Coverage |
| --- | --- |
| Indicator framework | All 52 registered built-ins compared on growing prefixes and two sessions. An open final candle was excluded. |
| Numeric accuracy | Independent expanded EMA weights, weighted averages and daily VWAP calculations plus the individual indicator fixtures. |
| Integration | Mock historical prices and simulated live quotes yielded matching five-minute OHLC, EMA and candle end times. |
| Timing | Completed multi-timeframe signals agreed on shared prefixes. Tests include short sessions, gaps, automatic reconnect and timed candle completion. |
| Cache | Fresh and incremental calculations, edits, limits, isolation, duplicate calls and concurrent access. |

## Repeat from the project directory

Use the project environment with the WebSocket extra installed.

```bash
.venv/bin/python -B checks/check_phase8.py
.venv/bin/python -B checks/check_live_indicators.py
.venv/bin/python -B checks/check_indicator_cache.py
.venv/bin/python -B examples/phase8_strategy.py
.venv/bin/python -B -m unittest discover -s tests -t . -q
(cd dist && shasum -a 256 -c breezex-0.9.0*.sha256)
```

## Package verification

Build the source archive, extract it, and build the wheel from that tree.
Compare the library files with the source checkout and run the full suite
separately against both the extracted tree and an offline wheel installation.
The wheel contains library modules and distribution metadata. The source
archive additionally includes checks, tests, examples and documentation.

## Scope and limits

The tests use synthetic prices, simulated ticks, dummy credentials and
mocked broker calls. They do not verify live exchange behavior, strategy
profitability, vendor-specific chart conventions or other Python versions.
The example joins on candle ends. Never use a higher timeframe close before
its end. Live calculations require a fresh warm-up after reconnect. Cache
timings depend on hardware, data and parameters. See the [main guide](../README.md)
for operating assumptions and method details.
