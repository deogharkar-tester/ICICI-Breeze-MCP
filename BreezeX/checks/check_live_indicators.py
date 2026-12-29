"""Run with synthetic quotes only, without credentials or a broker connection."""
from datetime import datetime
from queue import Queue
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from breezex import BreezeX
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
            events = Queue()
            handle = client.subscribe_indicator("NIFTY", "SMA", events.put, period=2)
            for minute, price in enumerate([100, 104, 109], start=15):
                now = now.replace(minute=minute)
                packet = [None] * 21
                packet[0], packet[2], packet[-2] = token, price, now.timestamp()
                send(packet)
            events.get(timeout=3)  # first candle is still warming up
            event = events.get(timeout=3)
            latest = client.get_latest_indicator("NIFTY", "SMA", period=2)
            if event != latest or event["values"]["SMA"] != 102:
                raise AssertionError("Closed-candle SMA mismatch")
            print(event)
            if not client.unsubscribe_indicator(handle):
                raise AssertionError("Missing subscription")
            print("PASS live indicator snapshots and callbacks")
        finally:
            client.ws_disconnect()


if __name__ == "__main__":
    main()
