"""Prove two independent signal callbacks overlap without a broker connection."""
from threading import Barrier
from unittest.mock import Mock, patch

import pandas as pd

from breezex import StrategyEngine
from breezex import trading_calendar as cal


def main():
    bot = StrategyEngine(timeframe=1)
    client = Mock()
    for name, symbol in (("trend", "RELIANCE"), ("momentum", "NIFTYETF")):
        bot.create_strategy(name, symbol)
        bot.set_signal_rules(name, indicators={"sma": [2]}, entry=("close", ">", "SMA_2"),
                             exit=("close", "<", "SMA_2"))
    client.get_live_freshness.side_effect = lambda names, **kw: {names[0]: {"is_fresh": True}}

    def candles(symbol, *args, **kwargs):
        times = pd.date_range("2026-12-28 09:15", periods=2, freq="min")
        return pd.DataFrame(dict(timestamp=times, candle_end=times + pd.Timedelta(minutes=1),
                                 close=[100, 101 if symbol == "RELIANCE" else 99], is_closed=True))

    client.get_live_candles.side_effect = candles
    ready = Barrier(2, timeout=5)

    def report(event):
        ready.wait()
        return event["signal"]

    bot.start()
    with patch.object(cal, "_now", return_value=cal._local("2026-12-28T09:17:01")):
        results = bot.run_multi_strategy_cycle(client, report, workers=2)
    print(results)
    if [row.get("result") for row in results.values()] != ["BUY", "SELL"]:
        raise AssertionError(results)


if __name__ == "__main__":
    main()
