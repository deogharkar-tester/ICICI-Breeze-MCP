"""Offline one-minute strategy with two higher intervals."""
import pandas as pd

from breezex import StrategyEngine


def main():
    engine = StrategyEngine(timeframe=1)
    engine.create_strategy("trend", "NIFTY", exchange="INDEX")
    engine.set_signal_rules("trend", timeframes={5: {"sma": [2]}, 15: {"ema": [2]}},
                            entry=[("close", ">", "TF5_SMA_2"), ("close", ">", "TF15_EMA_2")])
    times = pd.date_range("2026-01-27 09:15", periods=31, freq="min")
    prices = list(range(100, 131))
    bars = pd.DataFrame(dict(timestamp=times, candle_end=times + pd.Timedelta(minutes=1),
                             open=prices, high=prices, low=prices, close=prices, is_closed=True))
    event = engine.evaluate_signal("trend", bars, at="2026-01-27T09:46:00")
    print(event["signal"], event["values"], event["timeframe_ends"])
    if event["signal"] != "BUY" or event["values"]["TF5_SMA_2"] != 126.5:
        raise AssertionError(event)


if __name__ == "__main__":
    main()
