from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from breezex import (api, AuthenticationError, BreezeX, ConfigurationError, NetworkError,
                     SessionExpiredError, ValidationError)

ISSUED = b64encode(b"example:temporary").decode()


class StreamTests(TestCase):
    def setUp(self):
        self.root = self.enterContext(TemporaryDirectory())
        self.client = self.new()
        self.login = self.enterContext(patch.object(api, "fetch", return_value={"session_token": ISSUED}))
        self.factory = self.enterContext(patch("breezex.stream._new_socket"))
        self.socket = self.factory.return_value
        self.socket.connected = True

    def new(self):
        return BreezeX(api_key="key", api_secret="secret", session_token="login",
                       auto_refresh=False, instrument_dir=self.root)

    def test_lifecycle(self):
        t = self.client
        self.assertFalse(t.is_ws_connected())
        self.login.assert_not_called()
        result = t.ws_connect(timeout=4)
        self.assertEqual(set(result), {"status", "connected", "connected_at"})
        self.assertEqual(result["status"], "connected")
        self.assertEqual(result, t.ws_connect())
        self.socket.connect.assert_called_once()
        opts = self.socket.connect.call_args.kwargs
        self.assertEqual(opts["auth"], {"user": "example", "token": "temporary"})
        self.assertEqual(opts["transports"], ["websocket"])
        self.assertEqual(opts["wait_timeout"], 4)
        t.ws_disconnect()
        t.ws_disconnect()
        self.socket.disconnect.assert_called_once()
        self.assertIsNone(t.get_ws_status()["connected_at"])
        t.ws_connect()
        self.login.assert_called_once()
        self.assertEqual(self.socket.connect.call_count, 2)

    def test_drop(self):
        self.client.ws_connect()
        self.socket.connected = False
        self.assertEqual(self.client.get_ws_status()["status"], "dropped")
        self.factory.return_value = Mock(connected=True)
        self.assertTrue(self.client.ws_connect()["connected"])
        self.socket.disconnect.assert_called_once()

    def test_login_errors(self):
        self.login.return_value = {"session_token": "PRIVATE"}
        with self.assertRaises(AuthenticationError) as error:
            self.client.ws_connect()
        self.assertNotIn("PRIVATE", str(error.exception))
        self.socket.connect.assert_not_called()
        self.login.side_effect = SessionExpiredError("expired")
        with self.assertRaises(SessionExpiredError):
            self.new().ws_connect()

    def test_cleanup_and_sanitization(self):
        self.socket.connect.side_effect = RuntimeError("PRIVATE")
        with self.assertRaises(NetworkError) as error:
            self.client.ws_connect()
        self.assertNotIn("PRIVATE", str(error.exception))
        self.assertEqual(self.client.get_ws_status()["status"], "failed")
        self.socket.disconnect.assert_called_once()
        self.socket.connect.side_effect = None
        self.assertTrue(self.client.ws_connect()["connected"])

    def test_renewal(self):
        self.client.ws_connect()
        self.login.side_effect = AuthenticationError("denied")
        with self.assertRaises(AuthenticationError):
            self.client.renew_session("bad")
        self.assertTrue(self.client.is_ws_connected())
        self.login.side_effect = [{"session_token": ISSUED}, []]
        self.client.renew_session("new")
        self.socket.disconnect.assert_called_once()
        self.assertFalse(self.client.is_ws_connected())

    def test_concurrent_and_isolated(self):
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda _: self.client.ws_connect(), range(8)))
        self.assertTrue(all(r == results[0] for r in results))
        self.socket.connect.assert_called_once()
        other = self.new()
        self.assertFalse(other.is_ws_connected())
        other.ws_disconnect()
        self.assertTrue(self.client.is_ws_connected())

    def test_validation(self):
        for timeout in (False, 0, -1, "1", float("nan"), 121):
            with self.assertRaises(ValidationError):
                self.client.ws_connect(timeout=timeout)
        self.factory.side_effect = ConfigurationError("missing extra")
        with self.assertRaises(ConfigurationError):
            self.client.ws_connect()
        self.login.assert_not_called()
