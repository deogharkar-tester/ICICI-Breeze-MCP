"""Offline manual and strategy execution with synthetic OHLC candles."""
import pandas as pd
from breezex import BacktestEngine


def main():
    bt = BacktestEngine()
    bars = pd.DataFrame({
        "timestamp": pd.date_range("2026-01-05 09:15", periods=4, freq="min"),
        "open": [100, 102, 110, 105], "high": [105, 106, 112, 108],
        "low": [98, 100, 107, 101], "close": [104, 105, 108, 103],
    })
    bt.prepare_backtest_data(bars)
    replay = bt.replay_candles()
    replay.step()
    entry = replay.place_order("BUY", 2)
    replay.step()
    stop = replay.place_order("SELL", 2, "STOP_MARKET", trigger_price=103)
    replay.step()
    replay.step()
    print(replay.get_position())
    if replay.get_execution_price(entry) != 102 or replay.get_execution_price(stop) != 103:
        raise AssertionError("Unexpected next-open or stop fill")
    if replay.get_position()["realized_pnl"] != 2:
        raise AssertionError("Unexpected gross P&L")
    bt.set_entry_conditions(("close", "==", 104))
    bt.set_exit_conditions(("close", ">=", 108))
    result = bt.run_backtest(execute_orders=True, quantity=2)
    print(result[["candle_end", "SIGNAL", "POSITION_QTY", "AVG_PRICE", "REALIZED_PNL"]])
    if result.POSITION_QTY.tolist() != [0, 2, 2, 0] or result.REALIZED_PNL.iloc[-1] != 6:
        raise AssertionError("Unexpected automatic execution")
    print("PASS simulated fills, positions and gross realized P&L")


if __name__ == "__main__":
    main()
