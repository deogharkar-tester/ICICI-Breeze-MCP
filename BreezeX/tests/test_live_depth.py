from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import Mock, patch

import pandas as pd

from breezex import BreezeX, NetworkError, ValidationError
from tests.test_ticks import packet


def depth_packet(n=5):
    return ["4.2!123", 1700000000, [[101-i, 400+i, 4+i, 0, 101.05+i, 500+i, 5+i, 1]
                                    for i in range(n)]]


class LiveDepthTests(TestCase):
    def setUp(self):
        self.t = BreezeX(api_key="a", api_secret="b", session_token="c", auto_refresh=False,
                         instrument_dir=self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("breezex.api.fetch", side_effect=AssertionError("REST read")))
        self.enterContext(patch("breezex.stream._auth", return_value={}))
        self.socket = Mock(connected=True)
        self.enterContext(patch("breezex.stream._new_socket", return_value=self.socket))
        self.t.ws_connect()
        self.addCleanup(self.t.ws_disconnect)
        self.send = dict(c.args for c in self.socket.on.call_args_list)["stock"]
        for feed, token in (("depth", "4.2!123"), ("quote", "4.1!123")):
            with patch.object(self.t, "get_ws_tokens", return_value={"FUT": token}):
                self.t.ws_subscribe("FUT", feed=feed)
        self.pool = self.enterContext(ThreadPoolExecutor(2))

    def waiting(self, method, **kwargs):
        future = self.pool.submit(method, "FUT", timeout=2, **kwargs)
        until = monotonic()+1
        while not self.t._stream.depth.waiters:
            if monotonic() >= until:
                self.fail("Depth listener was not registered")
            sleep(.001)
        return future

    def test_frame(self):
        future = self.waiting(self.t.get_live_depth, levels=3)
        self.send(depth_packet())
        frame = future.result()
        self.assertEqual(frame.attrs["received_levels"], 5)
        self.assertEqual(frame.attrs["exchange_time"].timestamp(), 1700000000)
        self.assertEqual(frame.level.tolist(), [1, 2, 3])
        self.assertEqual(frame.bid_orders.tolist(), [4, 5, 6])
        self.assertEqual(frame.ask_orders.tolist(), [5, 6, 7])
        self.assertEqual(frame.ask_quantity.tolist(), [500, 501, 502])
        self.assertEqual(frame.spread.tolist(), [.05, 2.05, 4.05])
        self.assertEqual(self.t.get_tick_stats()["received"], 0)

    def test_missing_and_crossed(self):
        future = self.waiting(self.t.get_live_depth)
        data = depth_packet(3)
        data[1] = None
        data[2][0][0] = 0
        data[2][1][4] = 1
        data[2][2][6] = "NA"
        self.send(data)
        frame = future.result()
        self.assertEqual(frame.status.tolist(), ["ask_only", "crossed", "partial"])
        self.assertTrue(pd.isna(frame.spread.iloc[1]))
        self.assertIsNone(frame.attrs["exchange_time"])

    def test_callback_isolation_and_waiter_copy(self):
        seen = Queue()
        release = Event()
        self.addCleanup(release.set)
        def slow(event):
            event["levels"][0]["bid"] = -1
            seen.put("depth")
            release.wait(2)
        self.t.set_depth_callback(slow)
        self.t.set_tick_callback(lambda tick: seen.put(tick["ltp"]))
        future = self.waiting(self.t.wait_for_depth)
        self.send(depth_packet())
        self.assertEqual(seen.get(timeout=1), "depth")
        self.send(packet("4.1!123", 120, 23))
        self.assertEqual(seen.get(timeout=1), 120)
        self.assertEqual(future.result()["levels"][0]["bid"], 101)
        release.set()

    def test_unsubscribe(self):
        future = self.waiting(self.t.wait_for_depth)
        self.t.ws_unsubscribe("FUT", feed="depth")
        with self.assertRaises(NetworkError):
            future.result(timeout=1)
        self.send(depth_packet())
        self.send(packet("4.1!123", 120, 23))
        self.assertEqual(self.t.get_tick_stats()["received"], 1)
        self.assertEqual(self.t.get_depth_stats()["received"], 0)
        with self.assertRaises(ValidationError):
            self.t.wait_for_depth("FUT", timeout=0)

    def test_bad_frames_and_timeout(self):
        for rows in (None, [], [[1, 2]], [None]):
            self.send(["4.2!123", 0, rows])
        self.assertEqual(self.t.get_depth_stats()["invalid"], 4)
        self.assertIsNone(self.t.get_live_depth("FUT", timeout=0))
        for count in (0, 6, True):
            with self.assertRaises(ValidationError):
                self.t.get_live_depth("FUT", levels=count)

    def test_disconnect(self):
        future = self.waiting(self.t.wait_for_depth)
        self.t.ws_disconnect()
        with self.assertRaises(NetworkError):
            future.result(timeout=1)
        self.send(depth_packet())
        self.assertEqual(self.t.get_depth_stats()["received"], 0)
