from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, call, patch

from breezex import BreezeX, InvalidSymbolError, NetworkError, ValidationError
from test_instrument_frame import fixture


class SubscriptionTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.t = BreezeX(api_key="a", api_secret="b", session_token="c", instrument_dir=root)
        self.enterContext(patch("breezex.stream._auth", return_value={}))
        self.factory = self.enterContext(patch("breezex.stream._new_socket"))
        self.socket = self.factory.return_value
        self.socket.connected = True
        self.t.ws_connect()

    def test_alias_and_dynamic(self):
        self.assertEqual(self.t.ws_subscribe(["nifty", "NIFTY 50", "NIFTY"]), {"NIFTY": "4.1!NIFTY 50"})
        self.assertFalse(self.t.ws_subscribe("NIFTY"))
        self.t.ws_subscribe("RELIANCE")
        self.t.ws_unsubscribe(["NIFTY 50", "NIFTY"])
        self.assertFalse(self.t.ws_unsubscribe("NIFTY"))
        self.assertEqual(self.socket.emit.call_args_list, [
            call("join", "4.1!NIFTY 50"), call("join", "4.1!0012"), call("leave", "4.1!NIFTY 50")])

    def test_feeds_and_isolation(self):
        self.t.ws_subscribe("RELIANCE")
        self.t.ws_subscribe("RELIANCE", feed="depth")
        self.t.get_ws_subscriptions()["quote"].clear()
        self.assertEqual(self.t.ws_unsubscribe_all(feed="depth"), 1)
        self.assertEqual(self.t.get_ws_subscriptions(), {"quote": {"RELIANCE": "4.1!0012"}, "depth": {}})
        self.assertEqual(self.t.ws_unsubscribe_all(), 1)
        self.assertEqual(self.t.ws_unsubscribe_all(), 0)

    def test_preflight(self):
        with self.assertRaises(InvalidSymbolError):
            self.t.ws_subscribe(["NIFTY", "UNKNOWN"])
        with self.assertRaises(ValidationError):
            self.t.ws_subscribe("NIFTY", feed="wrong")
        self.socket.emit.assert_not_called()

    def test_disconnect_and_drop(self):
        self.t.ws_subscribe("NIFTY")
        self.socket.connected = False
        self.assertFalse(any(self.t.get_ws_subscriptions().values()))
        with self.assertRaises(NetworkError):
            self.t.ws_subscribe("NIFTY")
        self.factory.return_value = Mock(connected=True)
        self.t.ws_connect()
        self.t.ws_subscribe("NIFTY")
        self.t.ws_disconnect()
        self.assertFalse(any(self.t.get_ws_subscriptions().values()))

    def test_concurrent(self):
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(self.t.ws_subscribe, ["RELIANCE"]*8))
        self.assertEqual(sum(map(len, results)), 1)
        self.socket.emit.assert_called_once_with("join", "4.1!0012")

    def test_partial_failures(self):
        self.socket.emit.side_effect = [None, RuntimeError("PRIVATE"), RuntimeError("PRIVATE")]
        with self.assertRaises(NetworkError) as caught:
            self.t.ws_subscribe(["RELIANCE", "NIFTY"])
        self.assertNotIn("PRIVATE", str(caught.exception))
        with self.assertRaises(NetworkError):
            self.t.ws_unsubscribe_all()
        self.assertEqual(self.t.get_ws_subscriptions()["quote"], {"RELIANCE": "4.1!0012"})

    def test_remove_saved_token(self):
        self.t.ws_subscribe("RELIANCE")
        with patch.object(self.t, "get_ws_tokens", return_value={"RELIANCE": "4.1!123"}):
            with self.assertRaises(ValidationError):
                self.t.ws_subscribe("RELIANCE")
            self.t.ws_unsubscribe("RELIANCE")
        self.socket.emit.assert_called_with("leave", "4.1!0012")
