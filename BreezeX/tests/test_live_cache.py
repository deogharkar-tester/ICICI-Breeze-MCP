from queue import Queue
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

from breezex import BreezeX, ValidationError
from tests.test_ticks import packet
from tests.test_live_depth import depth_packet


class LiveCacheTests(TestCase):
    def setUp(self):
        self.root = self.enterContext(TemporaryDirectory())
        self.t = self.client()
        self.rest = self.enterContext(patch("breezex.api.fetch", side_effect=AssertionError("REST read")))
        self.enterContext(patch("breezex.stream._auth", return_value={}))
        self.socket = Mock(connected=True)
        self.factory = self.enterContext(patch("breezex.stream._new_socket", return_value=self.socket))
        self.addCleanup(self.t.ws_disconnect)
        self.t.ws_connect()
        self.handlers = dict(c.args for c in self.socket.on.call_args_list)
        self.send = self.handlers["stock"]
        self.subscribe()

    def client(self):
        return BreezeX(api_key="a", api_secret="b", session_token="c", auto_refresh=False,
                       instrument_dir=self.root)

    def subscribe(self):
        with patch.object(self.t, "get_ws_tokens", return_value={"FUT":"4.1!123", "ALIAS":"4.1!123"}):
            self.t.ws_subscribe(["FUT", "ALIAS"])
        with patch.object(self.t, "get_ws_tokens", return_value={"FUT":"4.2!123"}):
            self.t.ws_subscribe("FUT", feed="depth")

    def quote(self, price):
        self.send(packet("4.1!123", price, 23))

    def test_batch_and_latest(self):
        self.assertIsNone(self.t.get_cached_tick("FUT"))
        self.assertIsNone(self.t.get_cached_depth("FUT"))
        self.quote(10)
        self.quote(11)
        self.quote("nan")
        prices = self.t.get_cached_ltp_data(iter(["fut", "ALIAS", "FUT", "MISSING"]))
        self.assertEqual(prices, {"fut": 11, "ALIAS": 11, "FUT": 11, "MISSING": None})
        self.assertEqual(self.t.get_cached_ltp_data("FUT"), {"FUT": 11})
        self.assertIsNone(self.t.get_live_ltp("FUT", timeout=0))
        self.assertIsNone(self.client().get_cached_ltp("FUT"))
        self.rest.assert_not_called()

    def test_mutation_and_feed_separation(self):
        received = Queue()
        def change(book):
            book["levels"][0]["bid"] = -1
            received.put(self.t.get_cached_depth("FUT", levels=1))
        self.t.set_depth_callback(change)
        self.send(depth_packet())
        df = received.get(timeout=1)
        self.assertEqual(df.bid.tolist(), [101])
        df.loc[0, "bid"] = 0
        self.assertEqual(self.t.get_cached_depth("FUT").bid.iloc[0], 101)
        self.quote(10)
        self.t.get_cached_tick("FUT")["ltp"] = 0
        self.assertEqual(self.t.get_cached_ltp("FUT"), 10)
        self.t.ws_unsubscribe("ALIAS")
        self.assertIsNone(self.t.get_cached_ltp("FUT"))
        self.assertEqual(len(self.t.get_cached_depth("FUT")), 5)

    def test_receipt_age(self):
        with patch("breezex.ticks.monotonic", return_value=100) as now:
            self.quote(3)
            self.send(depth_packet())
            now.return_value = 102
            self.assertEqual(self.t.get_cached_ltp("FUT", max_age_seconds=2), 3)
            self.assertIsNone(self.t.get_cached_depth("FUT", max_age_seconds=1))
            now.return_value = 103
            self.assertIsNone(self.t.get_cached_tick("FUT", max_age_seconds=2))
            self.assertEqual(self.t.get_cached_ltp("FUT"), 3)

    def test_clear_and_refill(self):
        self.quote(10)
        self.send(depth_packet())
        self.assertEqual(self.t.clear_live_cache(feed="quote"), 1)
        self.assertIsNone(self.t.get_cached_tick("FUT"))
        self.assertIsNotNone(self.t.get_cached_depth("FUT"))
        self.quote(11)
        self.assertEqual(self.t.get_cached_ltp("FUT"), 11)
        self.assertEqual(self.t.clear_live_cache(), 2)
        self.assertEqual(self.t.clear_live_cache(), 0)

    def test_drop_and_reconnect(self):
        self.quote(10)
        self.send(depth_packet())
        self.handlers["disconnect"]("lost")
        self.socket.connected = False
        self.assertIsNone(self.t.get_cached_ltp("FUT"))
        self.assertIsNone(self.t.get_cached_depth("FUT"))
        self.factory.return_value = Mock(connected=True)
        self.t.ws_connect()
        self.subscribe()
        self.quote(12)  # event from the previous socket
        self.assertIsNone(self.t.get_cached_ltp("FUT"))

    def test_renewal(self):
        self.quote(10)
        with patch("breezex.client.api.call", return_value={}):
            self.t.renew_session("replacement")
        self.assertIsNone(self.t.get_cached_ltp("FUT"))

    def test_callback_backlog(self):
        started, release = Event(), Event()
        def slow(tick):
            started.set()
            release.wait(2)
        self.t.set_tick_callback(slow)
        try:
            self.quote(1)
            self.assertTrue(started.wait(1))
            for price in range(2, 1030):
                self.quote(price)
            self.assertGreater(self.t.get_tick_stats()["dropped_callbacks"], 0)
            self.assertEqual(self.t.get_cached_ltp("FUT"), 1029)
        finally:
            self.t.set_tick_callback(None)
            release.set()

    def test_validation(self):
        for limit in (-1, True, float("nan"), float("inf"), "3"):
            with self.assertRaises(ValidationError):
                self.t.get_cached_ltp("FUT", max_age_seconds=limit)
        with self.assertRaises(ValidationError):
            self.t.get_cached_depth("FUT", levels=0)
        with self.assertRaises(ValidationError):
            self.t.clear_live_cache(feed="wrong")

    def test_freshness_lifecycle(self):
        self.t.ws_unsubscribe_all()
        with patch("breezex.ticks.monotonic", return_value=10) as clock:
            self.subscribe()
            self.assertEqual(self.t.get_live_freshness()["ALIAS"]["status"], "waiting")
            clock.return_value = 16
            self.assertEqual(self.t.get_live_freshness()["FUT"]["status"], "overdue")
            self.quote(10)
            clock.return_value = 21
            report = self.t.get_live_freshness(iter(["fut", "ALIAS", "OTHER"]))
            self.assertTrue(report["fut"]["is_fresh"])
            self.assertEqual(report["ALIAS"]["age_seconds"], 5)
            self.assertEqual(report["OTHER"]["status"], "unsubscribed")
            self.assertEqual(self.t.get_live_freshness(feed="depth")["FUT"]["status"], "overdue")
            self.quote("nan")
            clock.return_value = 22
            self.assertEqual(self.t.get_live_freshness()["FUT"]["status"], "stale")
            self.assertIsNone(self.t.get_cached_ltp("FUT", max_age_seconds=5))
            self.quote(11)
            self.assertTrue(self.t.get_live_freshness()["FUT"]["is_fresh"])
            self.t.clear_live_cache()
            self.assertEqual(self.t.get_live_freshness()["FUT"]["waiting_seconds"], 0)
            self.t.ws_unsubscribe("ALIAS")
            self.assertEqual(self.t.get_live_freshness(), {})
        self.rest.assert_not_called()

    def test_exchange_age(self):
        from breezex.ticks import broker_time
        with patch("breezex.ticks._now", return_value=broker_time(1700000010)):
            self.send(depth_packet())
            self.assertTrue(self.t.get_live_freshness(feed="depth")["FUT"]["is_fresh"])
            report = self.t.get_live_freshness(feed="depth", max_exchange_age_seconds=9)
            self.assertEqual(report["FUT"]["status"], "stale_exchange")
            self.assertEqual(report["FUT"]["exchange_age_seconds"], 10)
            for stamp, expected in [(None, "missing_timestamp"), (1700000020, "future_timestamp"),
                                    (1700000000, "fresh")]:
                data = packet("4.1!123")
                data[-2] = stamp
                self.send(data)
                result = self.t.get_live_freshness("FUT", max_exchange_age_seconds=10)
                self.assertEqual(result["FUT"]["status"], expected)

    def test_freshness_loss(self):
        self.quote(10)
        self.socket.connected = False
        self.assertEqual(self.t.get_live_freshness("FUT")["FUT"]["status"], "dropped")
        self.t.ws_disconnect()
        self.assertEqual(self.t.get_live_freshness("FUT")["FUT"]["status"], "disconnected")

    def test_freshness_inputs(self):
        for options in (dict(feed="invalid"), dict(max_age_seconds=None), dict(max_age_seconds=-1),
                        dict(max_exchange_age_seconds=True), dict(max_age_seconds=float("nan")),
                        dict(max_exchange_age_seconds=float("inf"))):
            with self.assertRaises(ValidationError):
                self.t.get_live_freshness(**options)
