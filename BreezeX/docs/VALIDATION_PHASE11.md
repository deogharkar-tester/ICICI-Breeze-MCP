# BreezeX Phase 11 validation

Run these commands from the BreezeX source directory with an editable installation.
The validation environment used Python 3.12.16, pandas 3.1.2 and the WebSocket extra.

```bash
.venv/bin/python -B checks/check_phase11.py
.venv/bin/python -B -m unittest discover -s tests -t . -p 'test_option_strategy*.py' -q
.venv/bin/python -B -m unittest tests.test_phase11 -q
.venv/bin/python -B -m unittest discover -s tests -t . -q
```

The runner checks for missing demonstrations and runs each of the 34 examples in a separate process with a temporary working directory. The 275 option strategy tests and four cross-feature tests are included in the 1,336-test library suite.

## Cross-feature checks

| Scenario | Expected result with synthetic data |
| --- | --- |
| Capital, payoff and expiry | A 65-unit bull call spread costs ₹1,950 in net premium. Settlement P&L at 24,900, 25,030 and 25,100 is −₹1,950, ₹0 and ₹1,300. |
| Settlement and historical replay | A long straddle settles at ₹6,500 profit. A simulated expiry exit with ₹0.05 residual premium per leg and ₹4 brokerage yields ₹6,502.50. |
| Adjustment and re-entry | A put strike moves up 50 points. The basket exits at its premium target and re-enters on a fresh signal with the adjusted strike. The daily cap blocks new entries and permits the final exit. |
| Optimization and reports | The winning two-lot spread produces ₹146 net. The direct replay, leg P&L and report agree on one completed basket. |

## Distribution checks

Stage only the package, project metadata, documentation, examples, checks and tests in a temporary directory. Run `python3 -m build` to build the source archive and its wheel. Run `python3 -m twine check --strict dist/*` there. Install the wheel into a separate directory with dependencies available, verify the import location and compare package source files. Repeat the demonstrations and tests from outside the checkout.

## Scope

Synthetic instruments, quotes and candles exercise offline pricing, PAPER execution and historical replay. These checks do not establish broker connectivity, live fills or investment performance. Historical baskets require fixed strikes and a shared expiry. Automatic adjustment and rollover rules run in PAPER mode. Validation builds are temporary and do not change the release version.
