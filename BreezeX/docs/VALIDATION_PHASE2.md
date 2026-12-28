# BreezeX 0.3.0 validation • 27 December 2026

The local read-only wheel was installed in a new virtual environment on macOS
using Python 3.15.3 and pandas 3.1.2. Dependency checks passed. The test runner
imported the installed package in isolated mode. Other Python versions and
operating systems were not verified. The shared MCP environment was not upgraded.

| Check | Result |
| --- | --- |
| Offline tests against source and installed wheel | 90 passed in each |
| MCP regression tests | 3 passed |
| Combined smoke test against installed package | 38 passed, 0 failed, 0 skipped on final run |
| NSE symbol round trips | 6,102 non-index records and 41 index records |
| NFO contract resolution, tick and lot comparisons | 89,715 records |
| Strike ladders by side and maturity | 1,354 |
| Temporary CSV export and readback | 95,858 rows, 22 columns |

The combined check covered 37 methods and the instrument_df property.
It used live login, quotes, history, option chain, public master download and
five private account reads. Only response types were checked for account reads.
Renewal was simulated. Other checks used local data or calendar calculations.
No credentials were changed and no orders were sent.

The broker throttled the first option chain request. The final run passed with
a three-second pause before that check. The script checks symbol generation
independently. The library can still receive rate-limit errors.

Validation caught a fixed 15:30 cutoff in NFO history. Intraday filtering and
aggregation now use scheduled segment hours and include special weekend sessions.
On 24 December 2026 NIFTY cash history returned 75 five-minute bars, seven hourly
bars and one daily bar. The 29 December NIFTY future and 25,300 call and put each
returned 78 unique five-minute bars ending at 15:40 on 24 December.
Special sessions and index expiry cutoffs were tested offline.

Instrument comparisons used the 24 December ICICI snapshot. They establish
internal consistency, not independent price validation or tradability.
Calendar coverage is 2026–2027. MCX and order execution are outside this release.

## Repeat from the BreezeX directory

Use a new virtual environment with the wheel installed for the isolated checks.
Use a completed regular session instead of the historical example when needed.

```sh
python -m pip install dist/breezex-0.3.0-py3-none-any.whl
python -m pip check
python -I -c 'import breezex,unittest; print(breezex.__file__); raise SystemExit(not unittest.TextTestRunner().run(unittest.defaultTestLoader.discover(".")).wasSuccessful())'
python -I checks/check_instruments.py --all
python -I checks/check_symbols.py
python -I checks/check_indices.py
python -I checks/check_expiries.py
python -I checks/check_lot_sizes.py --all
python -I checks/check_pricing.py --all
python -I checks/check_breezex.py --session-date 2026-12-24
```

The last command reads account endpoints unless --skip-accounts is supplied.

Wheel SHA-256
`625f2979d112293d7a36c4952147e91995b33649af1342594b39863f29424928`
