"""Exercise the same two-connection validation path with deterministic market packets."""
from datetime import datetime
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from breezex import BreezeX
from breezex.trading_calendar import IST
from checks.check_phase5 import validate
from checks._fixtures import fixture
from tests.test_live_depth import depth_packet
from tests.test_ticks import packet


class StreamingIntegrationTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.client = BreezeX(api_key="a", api_secret="b", session_token="c", instrument_dir=root)
        self.enterContext(patch("breezex.api.fetch", side_effect=AssertionError("Unexpected REST")))
        self.enterContext(patch("breezex.stream._auth", return_value={}))
        self.now = datetime(2026, 12, 28, 10, 0, 7, tzinfo=IST)
        for module in ("stream", "ticks", "trading_calendar", "depth"):
            self.enterContext(patch(f"breezex.{module}._now", return_value=self.now))
        self.factory = self.enterContext(patch("breezex.stream._new_socket"))
        self.enterContext(patch("builtins.print"))

    def socket(self, deliver=True):
        socket = Mock(connected=True)
        callbacks = {}
        socket.on.side_effect = lambda event, handler: callbacks.update({event: handler})

        def drop():
            socket.connected = False
            callbacks["disconnect"]("transport close")

        def emit(action, token):
            if action != "join" or not deliver:
                return
            if token.startswith("4.2!"):
                data = depth_packet()
                data[0], data[1] = token, self.now.timestamp()
            else:
                data = packet(token, size=21 if "NIFTY" in token else 23)
                data[-2] = self.now.timestamp()
            callbacks["stock"](data)

        socket.eio.disconnect.side_effect = drop
        socket.emit.side_effect = emit
        return socket

    def test_both_connections_deliver(self):
        self.factory.side_effect = [self.socket(), self.socket()]
        self.assertEqual(validate(self.client, 1), set())
        self.assertEqual(self.client.get_tick_stats()["received"], 4)
        self.assertEqual(self.client.get_depth_stats()["received"], 2)

    def test_no_reuse_of_pre_drop_data(self):
        self.factory.side_effect = [self.socket(), self.socket(deliver=False)]
        self.assertEqual(validate(self.client, .5),
                         {"NIFTY candles", "quote NIFTY", "quote RELIANCE", "depth RELIANCE"})
