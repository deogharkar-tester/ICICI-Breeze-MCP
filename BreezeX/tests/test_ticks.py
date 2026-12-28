from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import Mock, patch

from breezex import BreezeX, NetworkError, ValidationError


def packet(token="4.1!NIFTY 50", last="102.5", size=21):
    data = [None] * size
    data[0], data[2], data[-2] = token, last, 1700000000
    return data


class TickTests(TestCase):
    def setUp(self):
        self.t = BreezeX(api_key="a", api_secret="b", session_token="c", auto_refresh=False,
                         instrument_dir=self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("breezex.api.fetch", side_effect=AssertionError("REST read")))
        self.enterContext(patch("breezex.stream._auth", return_value={}))
        self.socket = Mock(connected=True)
        self.factory = self.enterContext(patch("breezex.stream._new_socket", return_value=self.socket))
        self.t.ws_connect()
        self.addCleanup(self.t.ws_disconnect)
        self.handlers = dict(c.args for c in self.socket.on.call_args_list)
        self.send = self.handlers["stock"]
        tokens = {"NIFTY": "4.1!NIFTY 50", "NIFTY 50": "4.1!NIFTY 50", "FUT": "4.1!123"}
        with patch.object(self.t, "get_ws_tokens", return_value=tokens):
            self.t.ws_subscribe(tokens)

    def waiters(self, n):
        until = monotonic()+1
        while len(self.t._stream.ticks.waiters) != n:
            if monotonic() >= until:
                self.fail("Waiter registration timed out")
            sleep(.001)

    def test_callbacks(self):
        seen = Queue()
        self.t.set_tick_callback(seen.put)
        self.send(packet())
        self.send(packet())
        self.send(packet("4.1!123", 25, 23))
        a, b, c = [seen.get(timeout=1) for _ in range(3)]
        self.assertEqual([v["ltp"] for v in (a, b, c)], [102.5, 102.5, 25])
        self.assertEqual(a["trading_symbol"], "NIFTY")
        self.assertEqual(c["trading_symbol"], "FUT")
        self.assertEqual(c["last_trade_time"].timestamp(), 1700000000)
        self.assertEqual(str(c["received_at"].tzinfo), "Asia/Kolkata")
        self.t.set_tick_callback(None)
        self.send(packet())
        self.assertEqual(self.t.get_tick_stats()["received"], 4)
        self.assertTrue(seen.empty())

    def test_next_only(self):
        self.send(packet())
        self.assertIsNone(self.t.get_live_ltp("NIFTY", timeout=0))
        with ThreadPoolExecutor(3) as pool:
            one = pool.submit(self.t.get_live_ltp, "NIFTY 50", timeout=2)
            two = pool.submit(self.t.wait_for_tick, "NIFTY", timeout=2)
            any_tick = pool.submit(self.t.wait_for_tick, timeout=2)
            self.waiters(3)
            self.send(packet("4.1!123", 50, 23))
            self.send(packet(last=77))
            self.assertEqual(any_tick.result()["ltp"], 50)
            self.assertEqual(one.result(), 77)
            self.assertEqual(two.result()["ltp"], 77)

    def test_invalid_and_unsubscribed(self):
        for value in (None, [], packet("4.2!123"), packet("4.1!OTHER"), packet(size=5),
                      packet(last=True), packet(last="nan"), packet(last=-2), packet(last=0)):
            self.send(value)
        self.assertEqual(self.t.get_tick_stats()["invalid"], 5)
        self.t.ws_unsubscribe("NIFTY")
        self.send(packet())
        self.assertEqual(self.t.get_tick_stats()["received"], 0)
        with self.assertRaises(ValidationError):
            self.t.wait_for_tick("NIFTY", timeout=0)

    def test_disconnect_wakes_wait_and_blocks_old_socket(self):
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(self.t.wait_for_tick, timeout=2)
            self.waiters(1)
            self.handlers["disconnect"]("transport close")
            self.socket.connected = False
            with self.assertRaises(NetworkError):
                pending.result(timeout=1)
        self.factory.return_value = Mock(connected=True)
        self.t.ws_connect()
        with patch.object(self.t, "get_ws_tokens", return_value={"NIFTY":"4.1!NIFTY 50"}):
            self.t.ws_subscribe("NIFTY")
        self.send(packet())
        self.assertEqual(self.t.get_tick_stats()["received"], 0)

    def test_callback_exception_and_reentry(self):
        done = Event()
        def callback(tick):
            if tick["ltp"] == 1:
                raise RuntimeError("ignored")
            self.t.ws_unsubscribe("NIFTY")
            done.set()
        self.t.set_tick_callback(callback)
        self.send(packet(last=1))
        self.send(packet(last=2))
        self.assertTrue(done.wait(1))
        self.assertEqual(self.t.get_tick_stats()["callback_errors"], 1)

    def test_validation(self):
        with self.assertRaises(ValidationError):
            self.t.set_tick_callback(42)
        for bad in (True, -1, float("nan"), "1"):
            with self.assertRaises(ValidationError):
                self.t.wait_for_tick(timeout=bad)

    def test_slow_consumer_and_cancelled_queue(self):
        started, release, finished = Event(), Event(), Event()
        seen = []
        def callback(tick):
            seen.append(tick["ltp"])
            started.set()
            release.wait(2)
            if tick["ltp"] == 5000:
                finished.set()
        self.t.set_tick_callback(callback)
        self.send(packet(last=1))
        self.assertTrue(started.wait(1))
        try:
            for value in range(2, 1028):
                self.send(packet(last=value))
            self.assertEqual(self.t.get_tick_stats()["dropped_callbacks"], 2)
            self.t.ws_unsubscribe("NIFTY")
            self.send(packet("4.1!123", 5000, 23))
        finally:
            release.set()
        self.assertTrue(finished.wait(1))
        self.assertEqual(seen, [1, 5000])

    def test_wait_cancelled_on_leave(self):
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(self.t.wait_for_tick, "NIFTY", timeout=2)
            self.waiters(1)
            self.t.ws_unsubscribe("NIFTY")
            with self.assertRaises(NetworkError):
                pending.result(timeout=1)
