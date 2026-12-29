"""Offline CSV, gap detection and warm-up check with synthetic candles."""
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

from breezex import BacktestEngine, ValidationError


def main():
    bt = BacktestEngine()
    data = pd.DataFrame({
        "timestamp": pd.date_range("2026-01-05 09:15", periods=6, freq="5min"),
        "open": 100, "high": 110, "low": 99,
        "close": [100, 102, 104, 106, 108, 110], "volume": 100,
    })
    with TemporaryDirectory() as folder:
        path = Path(folder) / "candles.csv"
        data.to_csv(path, index=False)
        bars = bt.load_csv(path, timeframe=5, warmup_bars=2)
    bars["SMA_3"] = bt.sma(bars, 3)
    eligible = bars.loc[~bars.is_warmup]
    if len(eligible) != 4 or eligible.SMA_3.iloc[0] != 102:
        raise AssertionError("Incorrect warm-up")
    print(eligible[["timestamp", "close", "SMA_3"]].to_string(index=False))
    broken = data.drop(index=2)
    report = bt.validate_backtest_data(broken, timeframe=5)
    if report["missing"] != 1:
        raise AssertionError("Missing interval not detected")
    try:
        bt.prepare_backtest_data(broken, timeframe=5)
    except ValidationError:
        if len(bt.backtest_data) != len(data):
            raise AssertionError("Rejected load changed stored candles")
    else:
        raise AssertionError("Unexpected acceptance of missing candle")
    print("PASS CSV preparation, warm-up, gap detection and rollback")


if __name__ == "__main__":
    main()
