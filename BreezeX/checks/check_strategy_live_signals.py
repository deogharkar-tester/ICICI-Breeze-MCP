"""Verify strategy signals using simulated WebSocket quotes only."""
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
            bot.create_strategy("Trend", "NIFTY", exchange="INDEX")
            bot.set_signal_rules("Trend", indicators={"sma": [2]},
                                 entry=("close", ">", "SMA_2"), exit=("close", "<", "SMA_2"))
            bot.start()
            for minute, price in enumerate([100, 104, 109], start=15):
                now = now.replace(minute=minute)
                packet = [None] * 21
                packet[0], packet[2], packet[-2] = token, price, now.timestamp()
                send(packet)
            event = bot.get_live_signal("Trend", client)
            if event["signal"] != "BUY" or event["values"]["SMA_2"] != 102:
                raise AssertionError(f"Unexpected closed-candle signal {event}")
            print(event)
            print("PASS real-time indicator signal using simulated quotes")
        finally:
            client.ws_disconnect()


if __name__ == "__main__":
    main()
