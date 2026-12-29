"""Compare candle and tick triggers using a simulated quote subscription."""
from datetime import datetime
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from breezex import BreezeX, StrategyEngine
from breezex.trading_calendar import IST


def main():
    now = datetime(2026, 12, 28, 9, 14, tzinfo=IST)
    socket = Mock(connected=True)
    with (TemporaryDirectory() as root,
          patch("breezex.stream._new_socket", return_value=socket),
          patch("breezex.stream._auth", return_value={}),
          patch("breezex.api.fetch", side_effect=AssertionError("Unexpected broker call")),
          patch("breezex.trading_calendar._now", side_effect=lambda: now),
          patch("breezex.stream._now", side_effect=lambda: now),
          patch("breezex.ticks._now", side_effect=lambda: now)):
        client = BreezeX(api_key="offline", api_secret="offline", session_token="offline",
                         auto_refresh=False, instrument_dir=root)
        client.ws_connect()
        try:
            token = "4.1!NIFTY 50"
            with patch.object(client, "get_ws_tokens", return_value={"NIFTY": token}):
                client.ws_subscribe("NIFTY")
            send = dict(c.args for c in socket.on.call_args_list)["stock"]
            bot = StrategyEngine(timeframe=1)
            for trigger in ("CANDLE_CLOSE", "TICK"):
                bot.create_strategy(trigger, "NIFTY", exchange="INDEX", trigger=trigger)
                bot.set_signal_rules(trigger, indicators={"sma": [2]},
                                     entry=("close", ">", "SMA_2"), exit=("close", "<", "SMA_2"))
            bot.start()
            for minute, price in enumerate([100, 104, 98], start=15):
                now = now.replace(minute=minute)
                packet = [None] * 21
                packet[0], packet[2], packet[-2] = token, price, now.timestamp()
                send(packet)
            def show(event):
                print(event["trigger"], event["signal"], event["values"])
                return event["signal"]
            if bot.run_signal_cycle(client, show) != {"CANDLE_CLOSE": "BUY", "TICK": "SELL"}:
                raise AssertionError("Unexpected trigger signals")
            if bot.run_signal_cycle(client, show):
                raise AssertionError("Duplicate event dispatched")
            now = now.replace(second=1)
            packet[2], packet[-2] = 110, now.timestamp()
            send(packet)
            if bot.run_signal_cycle(client, show) != {"TICK": "BUY"}:
                raise AssertionError("Expected only a tick update")
            print("PASS closed candles, provisional ticks and duplicate filtering")
        finally:
            client.ws_disconnect()


if __name__ == "__main__":
    main()
