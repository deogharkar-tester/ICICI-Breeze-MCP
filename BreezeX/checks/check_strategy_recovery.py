"""Recover a PAPER fill and trailing stop, with no broker connection."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from breezex import BreezeX, StrategyEngine
if __package__:
    from .check_strategy_execution import simulation
else:
    from check_strategy_execution import simulation


def fresh_client(client):
    return BreezeX(api_key="offline", api_secret="offline", session_token="offline",
                   instrument_dir=client._instrument_dir, auto_refresh=False)


def main():
    with TemporaryDirectory() as root, simulation() as (engine, client, step):
        path = Path(root) / "strategy.sqlite"
        engine.save_state(path)
        engine.set_auto_protection("trend", trail_amount=4)
        engine.start()
        step(0, 101)
        step(0, 107)
        new_client = fresh_client(client)
        recovered = StrategyEngine.restore_state(path, client=new_client)
        print(recovered.get_strategy_status("trend"))
        print("Recovered stop", recovered.get_auto_protection("trend")["stop_price"])
        if recovered.get_strategy_status("trend")["status"] != "STOPPED":
            raise AssertionError("Unexpected restart")
        recovered.start("trend")
        tick = dict(client.get_cached_tick.return_value, ltp=103)
        with patch.object(new_client, "get_cached_tick", return_value=tick):
            result = recovered.run_signal_cycle(new_client, lambda e: e["reason"])
        print(result)
        if result != {"trend": "TRAILING_STOPLOSS"} or new_client.get_net_quantity("RELIANCE", mode="PAPER"):
            raise AssertionError("Expected a single protective exit")


if __name__ == "__main__":
    main()
