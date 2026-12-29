"""Replay synthetic closed candles through the PAPER signal callback."""
from unittest.mock import Mock, patch

import pandas as pd

from breezex import StrategyEngine
from breezex.trading_calendar import IST


def main():
    engine = StrategyEngine(timeframe=1)
    engine.create_strategy("trend", "NIFTY", exchange="INDEX")
    engine.set_signal_rules("trend", entry=("close", ">", 100), exit=("close", "<", 100))
    engine.set_signal_confirmation("trend", observations=2)
    engine.start()
    client = Mock()
    client.get_live_freshness.return_value = {"NIFTY": {"is_fresh": True}}
    prices = [101, 102, 103, 100, 104, 105, 99, 98]
    times = pd.date_range("2026-01-27 09:15", periods=len(prices), freq="min")
    bars = pd.DataFrame(dict(timestamp=times, candle_end=times + pd.Timedelta(minutes=1),
                             close=prices, is_closed=True))
    emitted = []
    for i, end in enumerate(bars.candle_end, 1):
        client.get_live_candles.return_value = bars.iloc[:i]
        with patch("breezex.trading_calendar._now", return_value=end.tz_localize(IST).to_pydatetime()):
            result = engine.run_signal_cycle(client, lambda event: event["signal"])
        print(end.time(), prices[i-1], result.get("trend", "-"))
        if result:
            emitted.append((i, result["trend"]))
    if emitted != [(2, "BUY"), (8, "SELL")]:
        raise AssertionError(emitted)


if __name__ == "__main__":
    main()
