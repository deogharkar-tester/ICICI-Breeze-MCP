"""Offline configuration smoke test using synthetic prices."""
from decimal import Decimal

import pandas as pd

from breezex import BacktestEngine, ValidationError


def main():
    bt = BacktestEngine(initial_capital=100000, mode="INTRADAY", brokerage=20, slippage=0.05)
    original = bt.get_backtest_config()
    updated = bt.configure_backtest(initial_capital=75000, mode="POSITIONAL")
    if updated["slippage"] != Decimal("0.05") or bt.cash != 75000:
        raise AssertionError("Unexpected settings")
    try:
        bt.configure_backtest(initial_capital=5000, mode="LIVE")
    except ValidationError:
        pass
    else:
        raise AssertionError("Live mode was accepted")
    if bt.get_backtest_config() != updated or bt.cash != 75000:
        raise AssertionError("A rejected update changed the engine")
    candles = pd.DataFrame({"close": [100, 104, 106]})
    if bt.sma(candles, 2).iloc[-1] != 105:
        raise AssertionError("Indicator mismatch")
    bt.reset_backtest(restore_initial=True)
    if bt.get_backtest_config() != original or bt.cash != 100000:
        raise AssertionError("Reset failed")
    print(bt.get_backtest_config())
    print("PASS offline backtest configuration, validation, indicators and reset")


if __name__ == "__main__":
    main()
