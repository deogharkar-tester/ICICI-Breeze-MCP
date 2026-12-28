from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import Mock, call, patch

from breezex import BreezeX, AuthenticationError, ValidationError
from checks._fixtures import fixture
from tests.test_ticks import packet


def handlers(socket):
    return dict(c.args for c in socket.on.call_args_list)


class RecoveryTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.t = BreezeX(api_key="a", api_secret="b", session_token="c", instrument_dir=root)
        self.auth = self.enterContext(patch("breezex.stream._auth", return_value={}))
        self.old, self.new = Mock(connected=True), Mock(connected=True)
        self.factory = self.enterContext(patch("breezex.stream._new_socket", return_value=self.old))
        self.addCleanup(self.t.ws_disconnect)

    def start(self, delay=.01):
        self.t.ws_connect(auto_reconnect=True, retry_delay=delay, max_retries=2)
        self.t.ws_subscribe(["NIFTY", "NIFTY 50"])
        self.t.ws_subscribe("RELIANCE", feed="depth")
        self.factory.return_value = self.new

    def drop(self):
        handlers(self.old)["disconnect"]("transport close")
        self.old.connected = False

    def finish(self):
        end = monotonic() + 2
        while self.t.get_ws_status()["status"] == "reconnecting" and monotonic() < end:
            sleep(.005)
        return self.t.get_ws_status()["status"]

    def test_automatic_without_polling(self):
        self.start()
        seen = Event()
        self.t.set_tick_callback(lambda tick: seen.set())
        handlers(self.old)["stock"](packet())
        self.assertTrue(seen.wait(1))
        seen.clear()
        joined = Event()
        self.new.emit.side_effect = lambda action, token: joined.set()
        self.drop()
        self.assertTrue(joined.wait(2))
        self.assertEqual(self.finish(), "connected")
        self.assertEqual(self.new.emit.call_args_list,
                         [call("join", "4.1!NIFTY 50"), call("join", "4.2!0012")])
        self.drop()
        handlers(self.old)["stock"](packet())
        self.assertIsNone(self.t.get_cached_ltp("NIFTY"))
        handlers(self.new)["stock"](packet())
        self.assertTrue(seen.wait(1))
        self.assertEqual(self.t.get_cached_ltp("NIFTY 50"), 102.5)
        self.assertEqual(self.factory.call_count, 2)

    def test_partial_replay_retries_full_plan(self):
        self.start()
        bad = Mock(connected=True)
        bad.emit.side_effect = [None, OSError()]
        self.factory.side_effect = [bad, self.new]
        plan = self.t.get_ws_subscriptions()
        self.drop()
        self.assertEqual(self.finish(), "connected")
        bad.disconnect.assert_called_once()
        self.assertEqual(self.t.get_ws_subscriptions(), plan)

    def test_exhaustion(self):
        self.start()
        self.factory.side_effect = OSError()
        self.old.connected = False
        self.assertEqual(self.finish(), "failed")
        self.assertEqual(self.factory.call_count, 3)
        self.assertFalse(any(self.t.get_ws_subscriptions().values()))

    def test_auth_stops(self):
        self.start()
        self.auth.side_effect = AuthenticationError()
        self.drop()
        self.assertEqual(self.finish(), "failed")
        self.assertEqual(self.factory.call_count, 2)

    def test_cancel(self):
        self.start(.05)
        self.drop()
        self.assertEqual(self.t.ws_connect()["status"], "reconnecting")
        self.t.ws_disconnect()
        sleep(.1)
        self.assertEqual(self.finish(), "disconnected")
        self.factory.assert_called_once()

    def test_renewal_cancels(self):
        self.start(.05)
        self.drop()
        self.assertEqual(self.t.get_ws_status()["status"], "reconnecting")
        with patch("breezex.api.call"):
            self.t.renew_session("new")
        sleep(.1)
        self.factory.assert_called_once()
        self.assertEqual(self.finish(), "disconnected")

    def test_updated_plan_on_second_drop(self):
        self.start()
        self.drop()
        self.assertEqual(self.finish(), "connected")
        self.t.ws_unsubscribe("NIFTY 50")
        another = self.factory.return_value = Mock(connected=True)
        with patch.object(self.t, "get_ws_tokens", return_value={"RELIANCE": "4.2!987"}):
            handlers(self.new)["disconnect"]()
            self.assertEqual(self.finish(), "connected")
        another.emit.assert_called_once_with("join", "4.2!987")

    def test_policy(self):
        for params in (dict(auto_reconnect=1), dict(max_retries=True), dict(max_retries=0),
                       dict(retry_delay=0), dict(retry_delay=float("nan"))):
            with self.assertRaises(ValidationError):
                self.t.ws_connect(**params)
        self.factory.assert_not_called()
