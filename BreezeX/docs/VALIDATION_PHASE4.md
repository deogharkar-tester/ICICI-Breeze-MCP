# BreezeX 0.5.0 validation • 27 December 2026

This local release was installed in a new virtual environment on macOS ARM64,
Python 3.15.3, pandas 3.1.2 and NumPy 2.5.5. The project’s editable installation
also reports 0.5.0. Other operating systems and dependency versions remain untested.

| Check | Result |
| --- | --- |
| Source and clean wheel tests | 167 passed in each run |
| MCP regressions | 3 passed |
| Full client check | 58 passed, 0 failed, 0 skipped |
| Shared snapshot and six detailed Phase 4 checks | 7 passed |
| Dependency checks | Passed in both environments |
| Archive and checksum | All 30 Python modules matched the source byte for byte |

The client check mixed live reads, local calculations, simulated session renewal
and five private account response-type checks. No orders or credential changes
were made. The detailed checks used the installed wheel.

## Shared snapshot results

The 18:40:43 IST NIFTY snapshot for 29 December 2026 contained 60 paired
strikes. The listed and snapshot ATM were 25,300. OI PCR was 0.6908, volume PCR
1.0095 and Max Pain 25,400. Mean ATM IV was 14.90% with an illustrative 6%
annual rate and zero dividend yield. The nearest absolute 0.30 Delta strikes
were 25,450 for calls and 25,150 for puts.

The runner blocked further broker reads after the initial chain, compared
snapshot identity across all reports, checked the IV columns against the Greeks
frame and verified the original data remained unchanged. The separate checks
verified NIFTY, BANKNIFTY and RELIANCE strike selection, three PCR windows,
60 direct payout sums, 22 repriced premiums and 110 finite-difference Greeks.

The market was closed. These checks validate calculations on broker-returned
data. They cannot establish open-session quote freshness, synchronous pricing
or complete exchange coverage. The ATM IV is sensitive to the valuation time.
See the [analytics guide](PHASE4.md) for units, partial chains and limitations.

## Repeat the validation

From the BreezeX directory, use the dedicated environment for a quick check.
The full option runs six additional scripts and consumes broker requests.

```bash
source .venv/bin/activate
python checks/check_phase4.py
python checks/check_phase4.py --full
```

To reproduce the clean installation and regression run, use a temporary
directory so local sources cannot shadow the wheel. The last two commands
require broker credentials. Add --skip-accounts to checks/check_breezex.py to omit
the private account reads.

```bash
(cd dist && shasum -a 256 -c breezex-0.5.0-py3-none-any.whl.sha256)
root=$(mktemp -d)
python3 -m venv "$root"
py="$root/bin/python"
"$py" -m pip install dist/breezex-0.5.0-py3-none-any.whl
"$py" -m pip check
cp -R tests checks "$root/"
"$py" -IB -m unittest discover -s "$root/tests" -t "$root"
"$py" -IB checks/check_breezex.py --session-date 2026-12-24
"$py" -IB checks/check_phase4.py --full
```
