"""Scan synthetic one-minute candles without credentials or subscriptions."""
import pandas as pd

from breezex import StrategyEngine


def main():
    engine = StrategyEngine(timeframe=1)
    engine.create_watchlist("Banks", ["ICICIBANK", "HDFCBANK", "SBIN"])
    engine.create_strategy("trend", "ICICIBANK", exchange="NSE")
    engine.set_signal_rules("trend", indicators={"sma": [2]},
                            entry=("close", ">", "SMA_2"), exit=("close", "<", "SMA_2"))
    times = pd.date_range("2026-01-27 09:15", periods=2, freq="min")

    def bars(prices):
        return pd.DataFrame(dict(timestamp=times, candle_end=times + pd.Timedelta(minutes=1),
                                 close=prices, is_closed=True))

    results = engine.scan_watchlist("Banks", "trend", at="2026-01-27T09:17:05",
                                    candles={"ICICIBANK": bars([100, 101]), "HDFCBANK": bars([102, 99])})
    for symbol, event in results.items():
        print(symbol, event["signal"], event["reason"])
    if [e["signal"] for e in results.values()] != ["BUY", "SELL", "HOLD"]:
        raise AssertionError(results)


if __name__ == "__main__":
    main()
