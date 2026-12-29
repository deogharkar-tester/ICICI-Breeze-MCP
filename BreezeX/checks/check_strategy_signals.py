"""Offline strategy example using synthetic prices. No broker connection."""
import pandas as pd
from breezex import IndicatorEngine


def main():
    ta = IndicatorEngine()
    bars = pd.DataFrame({
        "close": [3, 2, 1, 2, 3, 2, 1, 4],
        "volume": [100, 100, 100, 100, 150, 100, 100, 200],
        "is_closed": [True] * 7 + [False],
    })
    data = ta.calculate_indicators(bars, {"sma": [2, 3]}, completed_only=True)
    buy = [
        ("SMA_2", "crossover", "SMA_3"),
        {"OR": [("volume", ">", 120), ("close", ">", 3)]},
    ]
    sell = ("SMA_2", "crossunder", "SMA_3")
    data["SIGNAL"] = ta.generate_signal(data, buy, sell, completed_only=True)
    print(data)
    if data.SIGNAL.tolist() != [pd.NA, pd.NA, pd.NA, "HOLD", "BUY", "HOLD", "SELL", pd.NA]:
        raise AssertionError("Unexpected signals")
    print("PASS strategy signals")


if __name__ == "__main__":
    main()
