"""Offline entry and exit through the real BreezeX PAPER book."""
from contextlib import contextmanager
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd

from breezex import BreezeX, StrategyEngine
from breezex import trading_calendar as cal
if __package__:
    from ._fixtures import fixture
else:
    from _fixtures import fixture


@contextmanager
def simulation(*, download=fixture):
    now = cal._local("2026-12-28T10:00:01")
    with (TemporaryDirectory() as root,
          patch("breezex.instrument_master._download", side_effect=download),
          patch("breezex.api.fetch", side_effect=AssertionError("Unexpected broker request")),
          patch("socket.socket.connect", side_effect=AssertionError("Unexpected network")),
          patch.object(cal, "_now", return_value=now) as clock):
        client = BreezeX(api_key="offline", api_secret="offline", session_token="offline", instrument_dir=root)
        engine = StrategyEngine(timeframe=1)
        engine.create_strategy("trend", "RELIANCE", exchange="NSE")
        engine.set_signal_rules("trend", entry=("close", ">", 100), exit=("close", "<", 100))
        engine.set_auto_execution("trend", client, quantity=2)
        with (patch.object(client, "get_live_freshness", return_value={"RELIANCE": {"is_fresh": True}}),
              patch.object(client, "get_cached_tick") as tick,
              patch.object(client, "get_live_candles") as candles):
            def step(minute, price, callback=lambda event: event, *, quote=None):
                clock.return_value = now.replace(minute=minute)
                end = clock.return_value.replace(second=0, tzinfo=None)
                tick.return_value = dict(ltp=price, last_trade_time=clock.return_value) if quote is None else quote
                candles.return_value = pd.DataFrame([dict(timestamp=end-pd.Timedelta(minutes=1),
                                                          candle_end=end, close=price, is_closed=True)])
                return engine.run_signal_cycle(client, callback).get("trend")
            yield engine, client, step


def main():
    with simulation() as (engine, client, step):
        engine.start()
        results = []
        for minute, price in enumerate([101, 102, 99, 98]):
            report = step(minute, price)["execution"]
            print(report)
            results.append(report["status"])
        if results != ["FILLED", "SKIPPED", "FILLED", "SKIPPED"] or client.get_net_quantity("RELIANCE", mode="PAPER"):
            raise AssertionError(results)


if __name__ == "__main__":
    main()
