"""Offline illustration with synthetic prices and illustrative rates."""
from decimal import Decimal

import pandas as pd
from breezex import BacktestEngine


def main():
    bt = BacktestEngine(initial_capital=10000, brokerage=2, slippage=1)
    prices = [100, 100, 110]
    bars = pd.DataFrame({
        "timestamp": pd.date_range("2026-01-05 09:15", periods=3, freq="min"),
        "open": prices, "high": prices, "low": prices, "close": prices,
        "entry": [True, False, False],
    })
    bt.prepare_backtest_data(bars)
    bt.set_entry_conditions("entry")
    bt.set_exit_conditions(("entry", "==", False))
    bt.set_charge_schedule(
        effective_from="2026-01-01", exchange_pct=0.02, sebi_pct=0.001,
        stt_buy_pct=0, stt_sell_pct=0.1, stamp_duty_pct=0.01, gst_pct=18,
    )
    result = bt.run_backtest(execute_orders=True, quantity=10)
    print(result[["GROSS_PNL", "SLIPPAGE_COST", "TOTAL_CHARGES", "NET_PNL", "BALANCE"]])
    print(result.attrs["costs"])
    if result.TOTAL_CHARGES.iloc[-1] != Decimal("6.43") or result.NET_PNL.iloc[-1] != Decimal("72.57"):
        raise AssertionError("Charge or slippage mismatch")
    if result.attrs["capital"]["balance"] != Decimal("10072.57"):
        raise AssertionError("Capital ledger mismatch")
    print("PASS entry and exit costs, slippage and net balance")


if __name__ == "__main__":
    main()
