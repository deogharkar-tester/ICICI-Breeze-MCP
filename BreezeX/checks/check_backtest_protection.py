"""Verify protective exits on synthetic candles without a broker session."""
import pandas as pd
from breezex import BacktestEngine


def main():
    bt = BacktestEngine()
    bars = pd.DataFrame({
        "timestamp": pd.date_range("2026-01-05 09:15", periods=4, freq="min"),
        "open": [99, 100, 106, 107], "high": [100, 104, 112, 109],
        "low": [98, 97, 101, 104], "close": [99, 103, 110, 105],
    })
    bt.prepare_backtest_data(bars)
    bt.set_entry_conditions(("close", "==", 99))
    bt.set_stoploss(points=5)
    bt.set_target(risk_reward=3)
    bt.set_trailing_stoploss(points=6)
    bt.set_breakeven(points=4)
    result = bt.run_backtest(execute_orders=True, quantity=2)
    print(result[["candle_end", "POSITION_QTY", "STOPLOSS", "TARGET",
                  "EXIT_REASON", "REALIZED_PNL"]].to_string(index=False))
    if result.STOPLOSS.iloc[1:3].tolist() != [100, 106] or result.TARGET.iloc[1] != 115:
        raise AssertionError("Bad breakeven, trailing or risk-reward level")
    exit_trade = result.attrs["trades"][-1]
    if exit_trade["exit_reason"] != "TRAILING_STOPLOSS" or result.REALIZED_PNL.iloc[-1] != 12:
        raise AssertionError("Bad protective fill")
    print("PASS breakeven, risk-reward target, trailing stop and gross P&L")


if __name__ == "__main__":
    main()
