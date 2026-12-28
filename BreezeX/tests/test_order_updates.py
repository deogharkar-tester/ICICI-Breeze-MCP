from datetime import datetime
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import Mock, patch

from breezex import BreezeX, NetworkError, ValidationError
from breezex.trading_calendar import IST
from checks._fixtures import fixture
from tests.test_reconnect import handlers


def packet(kind="4"):
    data = [None]*47
    data[2:4] = ["private_user", "private_key"]
    data[11], data[14] = kind, "RELIND"
    if kind in ("4", "5"):
        data[13], data[15], data[20] = "NSE", "B", "P"
        data[23:29] = ["12 ABC", "10", "6", "4", "0", "0"]
    else:
        data[13], data[21], data[25] = "NFO", "S", "E"
        data[26:31] = ["34ABC", "65", "65", "0", "0"]
    return data


class OrderUpdateTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.t = BreezeX(api_key="a", api_secret="b", session_token="s", instrument_dir=root)
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Network")))
        self.enterContext(patch("breezex.stream._auth", return_value={}))
        self.socket = Mock(connected=True)
        self.factory = self.enterContext(patch("breezex.stream._new_socket", return_value=self.socket))
        self.addCleanup(self.t.unsubscribe_order_updates)
        self.events = Queue()

    def order(self, **changes):
        fields = dict(exchange="NSE", quantity=2, order_type="LIMIT",
                      price=100, transaction_type="BUY", paper_price=101)
        return self.t.place_order("RELIANCE", **(fields | changes))

    def test_paper_lifecycle(self):
        self.t.subscribe_order_updates(self.events.put)
        key = self.order(idempotency_key="test")
        self.order(idempotency_key="test")
        self.t.modify_order(key, price=99, paper_price=101)
        self.t.cancel_order(key)
        updates = [self.events.get(timeout=1) for _ in range(3)]
        self.assertEqual([u["event"] for u in updates], ["PLACED", "MODIFIED", "CANCELLED"])
        self.assertEqual(updates[-1]["cancelled_quantity"], 2)
        self.assertEqual(self.t.get_order_update_status()["received"], 3)
        self.factory.assert_not_called()

    def test_tick_trigger_then_fill(self):
        now = datetime(2026, 12, 28, 10, tzinfo=IST)
        self.enterContext(patch("breezex.trading_calendar._now", return_value=now))
        self.t.subscribe_order_updates(self.events.put)
        self.order(order_type="SL", trigger_price=99, paper_price=95)
        router = self.t._stream.ticks
        with router.condition:
            for price in (101, 102, 100):
                router.paper.observe(["RELIANCE"], dict(ltp=price, received_at=now, last_trade_time=now))
        self.assertEqual([self.events.get(timeout=1)["status"] for _ in range(3)],
                         ["TRIGGER_PENDING", "OPEN", "FILLED"])

    def test_failure_and_mutation(self):
        def callback(update):
            update["status"] = "changed"
            if update["event"] == "PLACED":
                raise ValueError("bad callback")
            self.events.put(get_ident())
        self.t.subscribe_order_updates(callback)
        key = self.order()
        self.t.cancel_order(key)
        self.assertNotEqual(self.events.get(timeout=1), get_ident())
        self.assertEqual(self.t.get_order_update_status()["callback_errors"], 1)
        self.assertEqual(self.t.get_order_status(key), "CANCELLED")

    def test_unsubscribe_discards_pending(self):
        entered, release = Event(), Event()
        def callback(update):
            entered.set()
            release.wait(2)
        self.t.subscribe_order_updates(callback)
        try:
            key = self.order()
            self.assertTrue(entered.wait(1))
            self.t.cancel_order(key)
            self.assertEqual(self.t.get_order_update_status()["queued"], 1)
            self.t.unsubscribe_order_updates()
            self.assertEqual(self.t.get_order_update_status()["queued"], 0)
        finally:
            release.set()

    def test_live_and_privacy(self):
        self.t.subscribe_order_updates(self.events.put, mode="LIVE")
        self.assertEqual(self.socket.connect.call_args.args[0], "https://livefeeds.icicidirect.com")
        self.assertEqual(self.t.get_trading_mode(), "PAPER")
        self.assertFalse(self.t.is_ws_connected())
        send = handlers(self.socket)["order"]
        self.order()
        send([])
        for kind in ("4", "5", "6", "7"):
            send(packet(kind))
            update = self.events.get(timeout=1)
            self.assertNotIn("private", str(update))
            self.assertEqual(update["trading_mode"], "LIVE")
            if kind in ("4", "5"):
                self.assertEqual((update["order_id"], update["status"], update["pending_quantity"]),
                                 ("12ABC", "PARTIALLY_FILLED", 6))
            else:
                self.assertEqual((update["transaction_type"], update["filled_quantity"]), ("SELL", 65))
        self.assertEqual(self.t.get_order_update_status()["invalid"], 1)
        self.t.unsubscribe_order_updates()
        send(packet())
        self.assertEqual(self.t.get_order_update_status()["received"], 4)
        self.socket.disconnect.assert_called_once()

    def test_reconnect(self):
        self.t.subscribe_order_updates(self.events.put, mode="LIVE")
        old = handlers(self.socket)
        new = self.factory.return_value = Mock(connected=True)
        self.socket.connected = False
        old["disconnect"]()
        end = monotonic() + 3
        while self.t.get_order_update_status()["status"] == "reconnecting" and monotonic() < end:
            sleep(.02)
        old["order"](packet())
        handlers(new)["order"](packet("7"))
        self.assertEqual(self.events.get(timeout=1)["order_id"], "34ABC")
        self.assertEqual(self.t.get_order_update_status()["received"], 1)

    def test_renewal_stops_feed(self):
        self.t.subscribe_order_updates(self.events.put, mode="LIVE")
        with patch("breezex.api.call"):
            self.t.renew_session("new")
        self.assertEqual(self.t.get_order_update_status()["status"], "disconnected")
        self.socket.disconnect.assert_called_once()

    def test_validation_and_failed_login(self):
        for args in (dict(callback=None), dict(callback=print, timeout=True), dict(callback=print, mode="other")):
            with self.assertRaises(ValidationError):
                self.t.subscribe_order_updates(**args)
        self.socket.connect.side_effect = OSError("private")
        with self.assertRaises(NetworkError):
            self.t.subscribe_order_updates(self.events.put, mode="LIVE")
        self.assertIsNone(self.t.get_order_update_status()["mode"])
