"""Offline historical replay with a synthetic EMA crossover."""
import pandas as pd
from breezex import BacktestEngine


def main():
    bt = BacktestEngine()
    bars = pd.DataFrame({
        "timestamp": pd.date_range("2026-01-05 09:15", periods=9, freq="min"),
        "open": 3, "high": 6, "low": 1, "close": [4, 3, 2, 1, 2, 3, 4, 3, 2],
    })
    bt.prepare_backtest_data(bars, warmup_bars=3)
    bt.register_strategy("EMA_CROSSOVER", fast_ema=2, slow_ema=3)
    replay = bt.replay_candles()
    for candle in replay:
        if candle.is_warmup:
            continue
        print(replay.current_time, candle.close, candle.SIGNAL)
        if candle.SIGNAL == "BUY":
            replay.pause()
    if replay.status != "PAUSED" or len(replay.history()) != 6:
        raise AssertionError("Unexpected pause point")
    for candle in replay.resume():
        print(replay.current_time, candle.close, candle.SIGNAL)
    pd.testing.assert_frame_equal(replay.history(), bt.run_backtest())
    if replay.status != "FINISHED" or replay.session_closed:
        raise AssertionError("End of file should not imply exchange close")
    print("PASS replay, pause, resume and batch parity")


if __name__ == "__main__":
    main()
