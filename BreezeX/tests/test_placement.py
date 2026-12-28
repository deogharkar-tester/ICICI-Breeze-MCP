from collections import deque
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from breezex import (BreezeX, BrokerError, OrderOutcomeUnknown, RateLimitError,
                     ValidationError)
from breezex.trading_calendar import IST
from checks._fixtures import fixture
from tests.test_ticks import packet


class PlacementTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.t = BreezeX(api_key="a", api_secret="secret", session_token="c", instrument_dir=root)
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Network")))
        self.now = datetime(2026, 12, 28, 10, tzinfo=IST)
        self.clock = self.enterContext(patch("breezex.trading_calendar._now", return_value=self.now))
        self.enterContext(patch("breezex.ticks._now", return_value=self.now))
        self.login = self.enterContext(patch("breezex.api.fetch", return_value={"session_token":"issued"}))
        self.http = self.enterContext(patch("breezex.placement.HTTPSConnection"))
        self.enterContext(patch("breezex.placement._writes", deque()))
        self.enterContext(patch("breezex.requests.budget"))
        self.conn = self.http.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200
        self.response.read.return_value = b'{"Status":200,"Success":{"order_id":"123ABC"},"Error":null}'

    def place(self, **kwargs):
        fields = dict(tradingsymbol="RELIANCE", exchange="NSE", transaction_type="BUY",
                      quantity=1, price=100, order_type="LIMIT")
        return self.t.place_order(**(fields | kwargs))

    def live(self):
        self.t.set_trading_mode("LIVE", confirm_live=True)

    def test_paper_isolation(self):
        key = self.place(paper_price=99.9)
        self.assertTrue(key.startswith("PAPER-"))
        record = self.t.get_paper_order(key)
        self.assertEqual(record["fill_price"], Decimal("99.9"))
        record["status"] = "changed"
        self.assertEqual(self.t.get_paper_order(key)["status"], "FILLED")
        self.assertNotEqual(key, self.place(paper_price=99.9, idempotency_key="second"))
        with self.assertRaises(ValidationError):
            self.t.get_paper_order("123ABC")
        self.login.assert_not_called()
        self.http.assert_not_called()

    def test_ioc_and_day(self):
        key = self.place(validity="IOC", paper_price=101)
        self.assertEqual(self.t.get_paper_order(key)["status"], "CANCELLED")
        key = self.place()
        self.assertEqual(self.t.get_paper_order(key)["status"], "OPEN")
        self.clock.return_value += timedelta(days=1)
        self.assertEqual(self.t.get_paper_order(key)["status"], "EXPIRED")

    def test_stream_matches_stop_and_cached_price(self):
        socket = Mock(connected=True)
        with patch("breezex.stream._auth", return_value={}), patch("breezex.stream._new_socket", return_value=socket):
            self.t.ws_connect()
            self.addCleanup(self.t.ws_disconnect)
            self.t.ws_subscribe("RELIANCE")
        send = dict(c.args for c in socket.on.call_args_list)["stock"]
        data = packet("4.1!0012", 90, 23)
        send(data)
        key = self.place(order_type="SL", trigger_price=99)
        self.assertFalse(self.t.get_paper_order(key)["triggered"])
        data[-2] = self.now.timestamp()
        data[2] = 101
        send(data)
        self.assertTrue(self.t.get_paper_order(key)["triggered"])
        self.assertEqual(self.t.get_paper_order(key)["status"], "OPEN")
        data[2] = 98
        send(data)
        self.assertEqual(self.t.get_paper_order(key)["fill_price"], 98)
        self.assertEqual(self.t.get_paper_order(self.place())["fill_price"], 98)
        self.http.assert_not_called()

    def test_guards(self):
        with self.assertRaises(ValidationError):
            self.place(confirm_live=True)
        self.live()
        for fields in ({}, {"confirm_live": 1}, {"confirm_live": True, "paper_price": 99},
                       {"confirm_live": True, "quantity": 0}):
            with self.assertRaises(ValidationError):
                self.place(**fields)
        self.clock.return_value += timedelta(hours=8)
        with self.assertRaises(ValidationError):
            self.place(confirm_live=True)
        self.login.assert_not_called()
        self.http.assert_not_called()

    def test_live_payload(self):
        self.live()
        self.assertEqual(self.place(confirm_live=True), "123ABC")
        method, path, body, headers = self.conn.request.call_args.args
        self.assertEqual((method, path), ("POST", "/breezeapi/api/v1/order"))
        self.assertEqual(json.loads(body), dict(stock_code="RELIND", exchange_code="NSE", product="cash",
                         action="buy", price="100", quantity="1", order_type="limit", validity="day"))
        expected = sha256((headers["X-Timestamp"] + body + "secret").encode()).hexdigest()
        self.assertEqual(headers["X-Checksum"], "token " + expected)
        self.assertEqual(headers["X-SessionToken"], "issued")
        self.conn.request.assert_called_once()

    def test_derivatives(self):
        self.live()
        for suffix, right, strike in [("25000 PUT","put","25000"), ("25000 CALL","call","25000"), ("FUT","others","0")]:
            self.place(confirm_live=True, tradingsymbol="NIFTY 29 DEC 2026 " + suffix,
                       exchange="NFO", quantity=65, transaction_type="SELL", order_type="SL", trigger_price=101)
            args = json.loads(self.conn.request.call_args.args[2])
            self.assertEqual((args["right"], args["strike_price"], args["stoploss"]), (right, strike, "101"))
            self.assertTrue(args["expiry_date"].startswith("2026-12-29T"))

    def test_unknown_never_retries(self):
        self.live()
        self.response.read.side_effect = [TimeoutError("private"), b'{}', b'bad', b'{"Status":200,"Success":{}}']
        for i in range(4):
            fields = dict(transaction_type="BUY" if i % 2 == 0 else "SELL")
            if i >= 2:
                fields.update(tradingsymbol="NIFTY 29 DEC 2026 FUT", exchange="NFO", quantity=65)
            with self.assertRaises(OrderOutcomeUnknown) as caught:
                self.place(confirm_live=True, **fields)
            self.assertNotIn("private", str(caught.exception))
            self.assertEqual(self.conn.request.call_count, i+1)

    def test_rejection(self):
        self.live()
        self.response.read.return_value = b'{"Status":400,"Success":null,"Error":"private"}'
        with self.assertRaises(BrokerError) as caught:
            self.place(confirm_live=True)
        self.assertNotIn("private", str(caught.exception))
        self.conn.request.assert_called_once()

    def test_limit(self):
        self.live()
        with patch("breezex.placement.monotonic", return_value=1):
            for i in range(10):
                self.place(confirm_live=True, idempotency_key=f"signal-{i}")
            with self.assertRaises(RateLimitError):
                self.place(confirm_live=True, idempotency_key="signal-10")
        self.assertEqual(self.conn.request.call_count, 10)

    def test_mode_change_before_dispatch(self):
        self.live()
        with patch("breezex.requests.budget.acquire", side_effect=lambda: self.t.set_trading_mode("PAPER")):
            with self.assertRaises(ValidationError):
                self.place(confirm_live=True)
        self.http.assert_not_called()

    def test_paper_modify(self):
        key = self.place(paper_price=101)
        old = self.t.get_paper_order(key)
        self.assertEqual(self.t.modify_order(key, quantity=3, price=101, paper_price=101), key)
        current = self.t.get_paper_order(key)
        self.assertEqual((current["order"].quantity, current["fill_price"]), (3, 101))
        self.assertEqual(old["order"].quantity, 1)
        self.assertNotIn("RELIANCE", self.t._stream.ticks.paper.pending)
        with self.assertRaises(ValidationError):
            self.t.modify_order(key, price=102)
        self.login.assert_not_called()
        self.http.assert_not_called()

    def test_failed_changes_are_atomic(self):
        key = self.place()
        old = self.t.get_paper_order(key)
        for changes in ({}, dict(price=100), dict(price=99.01), dict(quantity=0),
                        dict(trigger_price=99), dict(order_type="SL"), dict(confirm_live=True),
                        dict(price=99, paper_price=-1), dict(validity="GTC")):
            with self.assertRaises(ValidationError):
                self.t.modify_order(key, **changes)
            self.assertEqual(self.t.get_paper_order(key), old)
        self.clock.return_value += timedelta(days=1)
        with self.assertRaises(ValidationError):
            self.t.modify_order(key, price=101)

    def test_modify_stop(self):
        key = self.place()
        self.t.modify_order(key, order_type="SL", trigger_price=99, paper_price=101)
        self.assertTrue(self.t.get_paper_order(key)["triggered"])
        with self.assertRaises(ValidationError):
            self.t.modify_order(key, trigger_price=98)
        self.t.modify_order(key, quantity=2, paper_price=98)
        self.assertEqual(self.t.get_paper_order(key)["status"], "FILLED")

    def test_modify_ioc(self):
        key = self.place(order_type="SL", trigger_price=99)
        self.t.modify_order(key, order_type="LIMIT", validity="IOC", paper_price=101)
        self.assertEqual(self.t.get_paper_order(key)["status"], "CANCELLED")
        with self.assertRaises(ValidationError):
            self.t.modify_order(key, price=101)

    def live_open(self, quantity=1):
        self.live()
        key = self.place(confirm_live=True, quantity=quantity)
        self.conn.request.reset_mock()
        self.login.return_value = [dict(order_id=key, exchange_code="NSE", stock_code="RELIND",
            product_type="Cash", action="Buy", order_type="Limit", validity="Day", quantity=str(quantity),
            pending_quantity=str(quantity), cancelled_quantity="0", status="Ordered", price="100.00", stoploss="0")]
        return key

    def test_modify_live(self):
        key = self.live_open()
        self.assertEqual(self.t.modify_order(key, quantity=2, price=105, confirm_live=True), key)
        method, path, body, headers = self.conn.request.call_args.args
        self.assertEqual((method, path), ("PUT", "/breezeapi/api/v1/order"))
        self.assertEqual(json.loads(body), dict(order_id=key, exchange_code="NSE", quantity="2",
                         price="105", order_type="limit", stoploss="0", validity="day"))
        digest = sha256((headers["X-Timestamp"] + body + "secret").encode()).hexdigest()
        self.assertEqual(headers["X-Checksum"], "token " + digest)
        self.login.return_value[0].update(quantity="2", pending_quantity="2", price="105")
        self.t.modify_order(key, price=106, confirm_live=True)
        self.assertEqual(json.loads(self.conn.request.call_args.args[2])["quantity"], "2")

    def test_modify_live_guards(self):
        key = self.live_open()
        for fields in ({}, dict(confirm_live=1), dict(confirm_live=True, paper_price=101)):
            with self.assertRaises(ValidationError):
                self.t.modify_order(key, price=101, **fields)
        for changes in (dict(status="Executed"), dict(pending_quantity="0"), dict(price=101),
                        dict(order_id="other"), dict(action="Sell"), dict(cancelled_quantity="1")):
            with patch.dict(self.login.return_value[0], changes), self.assertRaises(ValidationError):
                self.t.modify_order(key, price=102, confirm_live=True)
        self.conn.request.assert_not_called()

    def test_modify_timeout(self):
        key = self.live_open()
        self.response.read.side_effect = TimeoutError()
        with self.assertRaises(OrderOutcomeUnknown):
            self.t.modify_order(key, quantity=3, confirm_live=True)
        with self.assertRaises(ValidationError):
            self.t.modify_order(key, quantity=3, confirm_live=True)
        self.conn.request.assert_called_once()

    def test_modify_nfo(self):
        self.live()
        key = self.place(confirm_live=True, tradingsymbol="NIFTY 29 DEC 2026 25000 CALL",
                         exchange="NFO", quantity=65)
        self.login.return_value = [dict(order_id=key, exchange_code="NFO", stock_code="NIFTY",
            product_type="Options", action="Buy", order_type="Limit", validity="Day", quantity="65",
            pending_quantity="65", cancelled_quantity="0", status="Ordered", price="100", stoploss="0",
            expiry_date="29-Dec-2026", right="Call", strike_price="25000")]
        with self.assertRaises(ValidationError):
            self.t.modify_order(key, quantity=66, confirm_live=True)
        self.t.modify_order(key, order_type="SL", trigger_price=99, confirm_live=True)
        data = json.loads(self.conn.request.call_args.args[2])
        self.assertEqual((data["right"], data["strike_price"], data["stoploss"]), ("call", "25000", "99"))

    def test_cancel_paper_removes_only_requested_order(self):
        key = self.place(order_type="SL", trigger_price=99, paper_price=101)
        other = self.place()
        self.assertEqual(self.t.cancel_order(key), key)
        router = self.t._stream.ticks
        with router.condition:
            router.paper.observe(["RELIANCE"], dict(ltp=98, received_at=self.now, last_trade_time=self.now))
        record = self.t.get_paper_order(key)
        self.assertEqual(record["status"], "CANCELLED")
        self.assertTrue(record["triggered"])
        self.assertIsNone(record["fill_price"])
        self.assertEqual(self.t.get_paper_order(other)["status"], "FILLED")
        self.assertFalse(router.paper.pending)
        with self.assertRaises(ValidationError):
            self.t.modify_order(key, quantity=3)
        self.login.assert_not_called()
        self.http.assert_not_called()

    def test_cancel_paper_guards(self):
        key = self.place()
        with self.assertRaises(ValidationError):
            self.t.cancel_order(key, confirm_live=True)
        self.t.cancel_order(key)
        for invalid in (None, "", "unknown", key, self.place(paper_price=99, idempotency_key="fill"), self.place(validity="IOC")):
            with self.assertRaises(ValidationError):
                self.t.cancel_order(invalid)
        expired = self.place(idempotency_key="expiry")
        self.clock.return_value += timedelta(days=1)
        with self.assertRaises(ValidationError):
            self.t.cancel_order(expired)
        self.assertEqual(self.t.get_paper_order(expired)["status"], "EXPIRED")

    def test_cancel_live_signed_once(self):
        key = self.live_open()
        self.response.read.return_value = b'{"Status":200,"Success":{"order_id":"123 ABC"}}'
        self.assertEqual(self.t.cancel_order(key, confirm_live=True), key)
        method, path, body, headers = self.conn.request.call_args.args
        self.assertEqual((method, path), ("DELETE", "/breezeapi/api/v1/order"))
        self.assertEqual(json.loads(body), {"order_id":key, "exchange_code":"NSE"})
        digest = sha256((headers["X-Timestamp"] + body + "secret").encode()).hexdigest()
        self.assertEqual(headers["X-Checksum"], "token " + digest)
        with self.assertRaises(ValidationError):
            self.t.cancel_order(key, confirm_live=True)
        with self.assertRaises(ValidationError):
            self.t.modify_order(key, quantity=3, confirm_live=True)
        self.conn.request.assert_called_once()

    def test_cancel_nfo_partial(self):
        self.live()
        key = self.place(confirm_live=True, tradingsymbol="NIFTY 29 DEC 2026 FUT",
                         exchange="NFO", quantity=130)
        self.login.return_value = [dict(order_id=key, exchange_code="NFO", stock_code="NIFTY",
            product_type="Futures", action="Buy", order_type="Limit", validity="Day", quantity="130",
            pending_quantity="65", cancelled_quantity="0", status="Partially Executed", price="100",
            stoploss="0", expiry_date="29-Dec-2026", right="Others", strike_price="0")]
        with self.assertRaises(ValidationError):
            self.t.modify_order(key, price=102, confirm_live=True)
        self.assertEqual(self.t.cancel_order(key, confirm_live=True), key)
        self.assertEqual(json.loads(self.conn.request.call_args.args[2]), dict(exchange_code="NFO", order_id=key))

    def test_cancel_live_guards(self):
        key = self.live_open()
        for confirmation in (1, False, "yes"):
            with self.assertRaises(ValidationError):
                self.t.cancel_order(key, confirm_live=confirmation)
        for changes in (dict(status="Executed"), dict(status="Cancelled"), dict(status="Rejected"),
                        dict(status="Partially Executed", pending_quantity="0"),
                        dict(status="Partially Executed", pending_quantity="0.5"),
                        dict(order_id="other"), dict(exchange_code="NFO"), dict(pending_quantity="0")):
            with patch.dict(self.login.return_value[0], changes), self.assertRaises(ValidationError):
                self.t.cancel_order(key, confirm_live=True)
        self.conn.request.assert_not_called()

    def test_cancel_mode_change(self):
        key = self.live_open()
        with patch("breezex.requests.budget.acquire", side_effect=lambda: self.t.set_trading_mode("PAPER")):
            with self.assertRaises(ValidationError):
                self.t.cancel_order(key, confirm_live=True)
        self.conn.request.assert_not_called()

    def test_cancel_unknown_blocks_replay(self):
        key = self.live_open()
        self.response.read.side_effect = TimeoutError("private")
        with self.assertRaises(OrderOutcomeUnknown):
            self.t.cancel_order(key, confirm_live=True)
        with self.assertRaises(ValidationError):
            self.t.cancel_order(key, confirm_live=True)
        self.conn.request.assert_called_once()

    def test_cancel_wrong_ack(self):
        key = self.live_open()
        self.response.read.return_value = b'{"Status":200,"Success":{"order_id":"wrong"}}'
        with self.assertRaises(OrderOutcomeUnknown):
            self.t.cancel_order(key, confirm_live=True)
        self.conn.request.assert_called_once()

    def test_cancel_renewed_session(self):
        key = self.live_open()
        with patch("breezex.api.call"):
            self.t.renew_session("new")
        self.live()
        with self.assertRaises(ValidationError):
            self.t.cancel_order(key, confirm_live=True)
        self.conn.request.assert_not_called()

    def test_cancel_expired_check(self):
        key = self.live_open()
        with patch("breezex.orders.monotonic", side_effect=[1, 7]), self.assertRaises(ValidationError):
            self.t.cancel_order(key, confirm_live=True)
        self.conn.request.assert_not_called()

    def test_paper_tracking(self):
        key = self.place()
        self.assertEqual(self.t.get_order_status(key), "OPEN")
        self.assertIsNone(self.t.wait_for_order(key, timeout=0))
        with patch("breezex.order_tracking.sleep", side_effect=lambda _: self.t.cancel_order(key)):
            result = self.t.wait_for_order(key)
        self.assertEqual((result["status"], result["cancelled_quantity"]), ("CANCELLED", 1))
        self.live()
        self.assertEqual(self.t.get_order_status(key), "CANCELLED")
        self.login.assert_not_called()
        self.http.assert_not_called()

    def test_paper_filled_and_expired(self):
        key = self.place(quantity=5, paper_price=99)
        info = self.t.get_order_details(key)
        self.assertEqual((info["filled_quantity"], info["pending_quantity"]), (5, 0))
        info["status"] = "OPEN"
        self.assertEqual(self.t.get_order_status(key), "FILLED")
        key = self.place()
        self.clock.return_value += timedelta(days=1)
        self.assertEqual(self.t.wait_for_order(key, timeout=0)["status"], "EXPIRED")

    def test_live_tracking_after_cancellation(self):
        key = self.live_open()
        self.t.cancel_order(key, confirm_live=True)
        self.login.return_value[0].update(status="Cancelled", pending_quantity="0", cancelled_quantity="1")
        self.t.set_trading_mode("PAPER")
        self.assertEqual(self.t.get_order_status(key), "CANCELLED")
        self.assertEqual(self.login.call_args.args[:2], ("order", {"exchange_code":"NSE","order_id":key}))
        self.conn.request.assert_called_once()

    def test_broker_tracking_progress(self):
        key = self.live_open()
        rows = self.login.return_value
        rows[0].update(quantity="10", pending_quantity="10")
        self.login.side_effect = [rows, [dict(rows[0], status="Partially Executed", pending_quantity="4")],
                                  [dict(rows[0], status="Executed", pending_quantity="0")]]
        self.assertEqual(self.t.get_order_status(key), "OPEN")
        with patch("breezex.order_tracking.sleep") as delay:
            result = self.t.wait_for_order(key)
        delay.assert_called_once()
        self.assertEqual((result["status"], result["filled_quantity"]), ("FILLED", 10))
        self.conn.request.assert_not_called()

    def test_partial_and_unknown_status(self):
        key = self.live_open()
        row = self.login.return_value[0]
        row.update(quantity="10", pending_quantity="4", status="Partially Executed")
        self.assertEqual(self.t.get_order_details(key)["filled_quantity"], 6)
        row.update(pending_quantity="0", cancelled_quantity="4", status="Partially Executed And Cancelled")
        detail = self.t.wait_for_order(key, timeout=0)
        self.assertEqual((detail["status"], detail["filled_quantity"]), ("PARTIALLY_FILLED_CANCELLED", 6))
        row.update(status="Partially Executed And Expired", cancelled_quantity="0")
        self.assertEqual(self.t.wait_for_order(key, timeout=0)["status"], "PARTIALLY_FILLED_EXPIRED")
        row.update(status="Unrecognized")
        self.assertEqual(self.t.get_order_status(key), "UNKNOWN")
        self.assertIsNone(self.t.wait_for_order(key, timeout=0))

    def test_external_order_read_only(self):
        self.login.side_effect = [{"session_token":"issued"},
            [dict(order_id="123 ABC", exchange_code="NFO", status="Rejected")]]
        self.assertEqual(self.t.get_order_status("123ABC", exchange="nfo"), "REJECTED")
        self.live()
        with self.assertRaises(ValidationError):
            self.t.cancel_order("123ABC", confirm_live=True)
        self.http.assert_not_called()

    def test_invalid_order_details(self):
        from breezex import InvalidResponseError
        key = self.live_open()
        row = self.login.return_value[0]
        for rows in ([], [row, row], [dict(row, order_id="X")], [dict(row, exchange_code="NFO")],
                     [dict(row, status="")], [dict(row, quantity="NaN")], [dict(row, pending_quantity=2)]):
            self.login.return_value = rows
            with self.assertRaises(InvalidResponseError):
                self.t.get_order_status(key)

    def test_tracking_validation(self):
        for args in (dict(timeout=True), dict(timeout=-1), dict(poll_interval=0),
                     dict(timeout=float("nan")), dict(poll_interval="1")):
            with self.assertRaises(ValidationError):
                self.t.wait_for_order("123", exchange="NSE", **args)
        for key, segment in (("123", None), ("PAPER-missing", "NSE"), ("", "NSE"), ("123", "invalid")):
            with self.assertRaises(ValidationError):
                self.t.get_order_status(key, exchange=segment)
        self.login.assert_not_called()

    def test_tracking_stops_on_session_change(self):
        key = self.live_open()
        self.login.reset_mock()
        def renew(_):
            with patch("breezex.api.call"):
                self.t.renew_session("new")
        with patch("breezex.order_tracking.sleep", side_effect=renew), self.assertRaises(ValidationError):
            self.t.wait_for_order(key, exchange="NSE")
        self.login.assert_called_once()
        self.conn.request.assert_not_called()

    def test_paper_tradebook(self):
        key = self.place(quantity=3, paper_price="99.90")
        pending = self.place()
        self.assertIsNone(self.t.get_execution_price(pending))
        self.t.cancel_order(pending)
        self.assertTrue(self.t.get_tradebook(order_id=pending).empty)
        self.assertEqual(self.t.get_execution_price(key), Decimal("99.90"))
        book = self.t.get_tradebook()
        self.assertEqual(book.order_id.tolist(), [key])
        self.assertEqual(book.quantity.tolist(), [3])
        book.loc[0, "quantity"] = 0
        self.assertEqual(self.t.get_tradebook(order_id=key).quantity.tolist(), [3])
        self.assertTrue(self.t.get_tradebook("NFO").empty)
        self.assertTrue(self.t.get_tradebook(end=self.now - timedelta(seconds=1)).empty)
        self.live()
        self.assertEqual(self.t.get_execution_price(key), Decimal("99.90"))
        self.assertEqual(len(self.t.get_tradebook(mode="PAPER")), 1)
        self.login.assert_not_called()
        self.http.assert_not_called()

    def test_delayed_paper_trade_time(self):
        key = self.place()
        later = self.now + timedelta(minutes=2)
        router = self.t._stream.ticks
        with router.condition:
            router.paper.observe(["RELIANCE"], dict(ltp=97, received_at=later, last_trade_time=later))
        self.assertTrue(self.t.get_tradebook().empty)
        self.assertEqual(self.t.get_tradebook(end=later).exchange_trade_time.iloc[0], later)
        self.assertEqual(self.t.get_execution_price(key), 97)

    def test_execution_average_after_partial_cancellation(self):
        key = self.live_open(quantity=5)
        self.login.return_value[0].update(status="Partially Executed", pending_quantity="1")
        self.t.cancel_order(key, confirm_live=True)
        self.login.return_value = [
            dict(exchange_code="NSE", action="B", execution_price="100.05", executed_quantity="1",
                 trade_id="A", stock_code="RELIND"),
            dict(exchange_code="NSE", action="B", execution_price="100.15", executed_quantity="3",
                 trade_id="B", stock_code="RELIND")]
        self.assertEqual(self.t.get_execution_price(key), Decimal("100.125"))
        self.assertEqual(self.login.call_args.args[:2], ("trades", dict(exchange_code="NSE", order_id=key)))
        book = self.t.get_tradebook(order_id=key)
        self.assertEqual(book.action.tolist(), ["BUY", "BUY"])
        self.assertEqual(book.trade_id.tolist(), ["A", "B"])
        self.assertEqual(book.quantity.tolist(), [1, 3])
        self.conn.request.assert_called_once()

    def test_live_trade_list(self):
        self.login.side_effect = [{"session_token":"issued"}, [dict(exchange_code="NFO", order_id="123 ABC",
            action="Sell", average_cost="42.25", quantity="65", client_id="private", total_taxes="1.50")]]
        book = self.t.get_tradebook("NFO", mode="LIVE")
        self.assertEqual(book.order_id.tolist(), ["123ABC"])
        self.assertNotIn("client_id", book)
        self.assertEqual(book.average_cost.iloc[0], Decimal("42.25"))
        self.assertEqual(book.taxes.iloc[0], "1.50")
        self.assertEqual(self.login.call_args.args[:2], ("trades", dict(exchange_code="NFO",
            from_date="2026-12-27T18:30:00.000Z", to_date="2026-12-28T04:30:00.000Z")))
        self.assertEqual(self.t.get_trading_mode(), "PAPER")
        self.http.assert_not_called()

    def test_empty_broker_trades(self):
        self.login.side_effect = [{"session_token":"issued"}, [], []]
        self.assertIsNone(self.t.get_execution_price("123 ABC", exchange="NSE"))
        frame = self.t.get_tradebook(mode="LIVE")
        self.assertTrue(frame.empty)
        self.assertIn("execution_price", frame)

    def test_bad_trade_response(self):
        from breezex import InvalidResponseError
        key = self.live_open()
        row = dict(exchange_code="NSE", executed_quantity="2", execution_price="150", trade_id="id")
        for rows in ([row, row], [dict(row, exchange_code="NFO")], [dict(row, order_id="another")],
                     [dict(row, execution_price="NaN")], [dict(row, executed_quantity="0")], {}, [None]):
            self.login.return_value = rows
            with self.assertRaises(InvalidResponseError):
                self.t.get_execution_price(key)
        self.conn.request.assert_not_called()

    def test_trade_lookup_guards(self):
        from breezex import InvalidDateRangeError
        with self.assertRaises(InvalidDateRangeError):
            self.t.get_tradebook(start="2026-12-28")
        with self.assertRaises(ValidationError):
            self.t.get_tradebook(order_id="123", mode="LIVE")
        for key, exchange in (("123", None), ("PAPER-missing", "NSE"), (None, None), ("", "NFO")):
            with self.assertRaises(ValidationError):
                self.t.get_execution_price(key, exchange=exchange)
        self.login.assert_not_called()

    def stop(self, **overrides):
        fields = dict(tradingsymbol="RELIANCE", exchange="NSE", transaction_type="SELL",
                      quantity=2, trigger_price=100, price=99)
        return self.t.place_stoploss_order(**(fields | overrides))

    def test_stoploss_gap_and_recovery(self):
        socket = Mock(connected=True)
        with patch("breezex.stream._auth", return_value={}), patch("breezex.stream._new_socket", return_value=socket):
            self.t.ws_connect()
            self.addCleanup(self.t.ws_disconnect)
            self.t.ws_subscribe("RELIANCE")
        send = dict(c.args for c in socket.on.call_args_list)["stock"]
        key = self.stop(paper_price=101)
        info = self.t.get_order_details(key)
        self.assertEqual((info["status"], info["raw_status"], info["pending_quantity"]),
                         ("TRIGGER_PENDING", "OPEN", 2))
        self.assertIsNone(self.t.wait_for_order(key, timeout=0))
        data = packet("4.1!0012", 98, 23)
        data[-2] = self.now.timestamp()
        send(data)
        self.assertEqual(self.t.get_order_status(key), "OPEN")
        self.assertTrue(self.t.get_paper_order(key)["triggered"])
        self.assertIsNone(self.t.get_execution_price(key))
        data[2] = 99
        send(data)
        self.assertEqual(self.t.get_order_status(key), "FILLED")
        self.assertEqual(self.t.get_execution_price(key), 99)
        self.assertEqual(self.t.get_tradebook(order_id=key).action.tolist(), ["SELL"])
        self.login.assert_not_called()
        self.http.assert_not_called()

    def test_stoploss_buy_modify_and_cancel(self):
        key = self.stop(transaction_type="BUY", price=101, paper_price=99)
        self.assertEqual(self.t.get_order_status(key), "TRIGGER_PENDING")
        self.t.modify_order(key, trigger_price=100.5, paper_price=100)
        self.assertEqual(self.t.get_order_status(key), "TRIGGER_PENDING")
        self.t.cancel_order(key)
        self.assertEqual(self.t.get_order_status(key), "CANCELLED")
        key = self.stop(transaction_type="BUY", price=100, paper_price=100)
        self.assertEqual(self.t.get_execution_price(key), 100)

    def test_stoploss_guards(self):
        for args in (dict(transaction_type="BUY"), dict(price=101), dict(trigger_price=None),
                     dict(price=None), dict(validity="IOC"), dict(trigger_price=100.01),
                     dict(quantity=0), dict(confirm_live=True)):
            with self.subTest(args=args), self.assertRaises(ValidationError):
                self.stop(**args)
        self.live()
        with self.assertRaises(ValidationError):
            self.stop()
        with self.assertRaises(ValidationError):
            self.stop(confirm_live=True, paper_price=101)
        self.login.assert_not_called()
        self.http.assert_not_called()

    def test_stoploss_live_option(self):
        self.live()
        args = dict(tradingsymbol="NIFTY 29 DEC 2026 25000 PUT", exchange="NFO", confirm_live=True)
        with self.assertRaises(ValidationError):
            self.stop(**args, quantity=64)
        self.assertEqual(self.stop(**args, quantity=65), "123ABC")
        self.conn.request.assert_called_once()
        method, path, body, _ = self.conn.request.call_args.args
        self.assertEqual((method, path), ("POST", "/breezeapi/api/v1/order"))
        payload = json.loads(body)
        self.assertEqual((payload["order_type"], payload["action"], payload["stoploss"],
                          payload["price"], payload["validity"], payload["right"]),
                         ("stoploss", "sell", "100", "99", "day", "put"))

    def test_stoploss_live_timeout(self):
        self.live()
        self.response.read.side_effect = TimeoutError()
        with self.assertRaises(OrderOutcomeUnknown):
            self.stop(confirm_live=True)
        self.conn.request.assert_called_once()

    def target(self, **changes):
        fields = dict(tradingsymbol="RELIANCE", exchange="NSE", transaction_type="SELL",
                      quantity=2, target_price=105)
        return self.t.place_target_order(**(fields | changes))

    def test_target_sell_tick(self):
        key = self.target(paper_price=100)
        self.assertEqual(self.t.get_order_status(key), "OPEN")
        self.assertIsNone(self.t.get_execution_price(key))
        router = self.t._stream.ticks
        with router.condition:
            router.paper.observe(["RELIANCE"], dict(ltp=106, received_at=self.now, last_trade_time=self.now))
        self.assertEqual(self.t.get_execution_price(key), 106)
        self.assertEqual(self.t.get_tradebook(order_id=key).action.tolist(), ["SELL"])
        self.login.assert_not_called()
        self.http.assert_not_called()

    def test_target_buy_edit_cancel(self):
        key = self.target(transaction_type="BUY", paper_price=110)
        self.assertEqual(self.t.get_order_status(key), "OPEN")
        self.t.modify_order(key, price=108, paper_price=107)
        self.assertEqual(self.t.get_execution_price(key), 107)
        other = self.target(target_price=None, price=110, paper_price=100)
        self.t.cancel_order(other)
        self.assertEqual(self.t.get_order_status(other), "CANCELLED")

    def test_target_ioc_and_independent_stop(self):
        stop = self.stop(paper_price=101)
        self.assertEqual(self.t.get_order_status(self.target(validity="IOC", paper_price=104)), "CANCELLED")
        self.assertEqual(self.t.get_order_status(self.target(validity="IOC", paper_price=105, idempotency_key="target2")), "FILLED")
        self.assertEqual(self.t.get_order_status(stop), "TRIGGER_PENDING")

    def test_target_validation(self):
        for fields in (dict(target_price=None), dict(price=105), dict(target_price=0),
                       dict(target_price=100.01), dict(quantity=0), dict(confirm_live=True),
                       dict(validity="GTC"), dict(transaction_type="LONG")):
            with self.subTest(fields=fields), self.assertRaises(ValidationError):
                self.target(**fields)
        self.live()
        for fields in ({}, dict(confirm_live=True, paper_price=100)):
            with self.assertRaises(ValidationError):
                self.target(**fields)
        self.login.assert_not_called()
        self.http.assert_not_called()

    def test_target_live_option(self):
        self.live()
        fields = dict(tradingsymbol="NIFTY 29 DEC 2026 25000 CALL", exchange="NFO", confirm_live=True)
        with self.assertRaises(ValidationError):
            self.target(**fields, quantity=64)
        self.assertEqual(self.target(**fields, quantity=65), "123ABC")
        self.conn.request.assert_called_once()
        method, path, body, _ = self.conn.request.call_args.args
        self.assertEqual((method, path), ("POST", "/breezeapi/api/v1/order"))
        payload = json.loads(body)
        self.assertEqual((payload["order_type"], payload["price"], payload["action"], payload["right"]),
                         ("limit", "105", "sell", "call"))
        self.assertNotIn("stoploss", payload)

    def test_target_live_timeout(self):
        self.live()
        self.response.read.side_effect = TimeoutError()
        with self.assertRaises(OrderOutcomeUnknown):
            self.target(confirm_live=True)
        self.conn.request.assert_called_once()

    def test_trailing_sell_step_and_reversal(self):
        key = self.stop(paper_price=105)
        trail = self.t.trailing_stoploss
        self.assertIsNone(trail(key, trail_amount=5, step=2, paper_price=106.9))
        self.assertEqual(trail(key, trail_amount=5, step=2, paper_price=107), key)
        self.assertIsNone(trail(key, trail_amount=5, paper_price=106))
        self.assertIsNone(trail(key, trail_amount=5, paper_price=107))
        order = self.t.get_paper_order(key)["order"]
        self.assertEqual((order.trigger_price, order.price, order.quantity), (102, 101, 2))
        self.assertEqual(self.t.get_order_status(key), "TRIGGER_PENDING")
        self.login.assert_not_called()
        self.http.assert_not_called()

    def test_trailing_buy_option(self):
        key = self.stop(tradingsymbol="NIFTY 29 DEC 2026 25000 PUT", exchange="NFO",
                        transaction_type="BUY", price="100.10", paper_price=95, quantity=65)
        self.assertEqual(self.t.trailing_stoploss(key, trail_amount="2.05", paper_price=94), key)
        self.assertIsNone(self.t.trailing_stoploss(key, trail_amount="2.05", paper_price=95))
        order = self.t.get_paper_order(key)["order"]
        self.assertEqual((order.trigger_price, order.price), (Decimal("96.05"), Decimal("96.15")))

    def test_trailing_guardrails(self):
        key = self.stop(paper_price=105)
        before = self.t.get_paper_order(key)
        for fields in (dict(step=0), dict(step=.01), dict(trail_amount=-1), dict(trail_amount=True),
                       dict(trail_amount="NaN"), dict(paper_price=100), dict(confirm_live=True)):
            with self.assertRaises(ValidationError):
                self.t.trailing_stoploss(key, **(dict(trail_amount=2, paper_price=110) | fields))
        self.assertEqual(self.t.get_paper_order(key), before)
        self.t.cancel_order(key)
        for invalid in (key, self.target(paper_price=100), self.stop(paper_price=98, idempotency_key="gap"),
                        self.stop(paper_price=100, idempotency_key="filled")):
            with self.assertRaises(ValidationError):
                self.t.trailing_stoploss(invalid, trail_amount=2, paper_price=110)

    def test_trailing_stream_and_fill(self):
        from breezex import StaleQuoteError
        key = self.stop(paper_price=105)
        with self.assertRaises(StaleQuoteError):
            self.t.trailing_stoploss(key, trail_amount=3)
        socket = Mock(connected=True)
        with patch("breezex.stream._auth", return_value={}), patch("breezex.stream._new_socket", return_value=socket):
            self.t.ws_connect()
            self.addCleanup(self.t.ws_disconnect)
            self.t.ws_subscribe("RELIANCE")
        send = dict(c.args for c in socket.on.call_args_list)["stock"]
        data = packet("4.1!0012", 110, 23)
        send(data)
        with self.assertRaises(StaleQuoteError):
            self.t.trailing_stoploss(key, trail_amount=3)
        data[-2] = self.now.timestamp()
        send(data)
        self.assertEqual(self.t.trailing_stoploss(key, trail_amount=3), key)
        data[2] = 107
        send(data)
        self.assertEqual(self.t.get_execution_price(key), 107)

    def live_stop(self):
        self.live()
        key = self.stop(confirm_live=True)
        self.conn.request.reset_mock()
        self.login.return_value = [dict(order_id=key, exchange_code="NSE", stock_code="RELIND",
            product_type="Cash", action="Sell", order_type="Stoploss", validity="Day", quantity="2",
            pending_quantity="2", cancelled_quantity="0", status="Trigger Pending", price="99", stoploss="100")]
        return key

    def test_trailing_live_rechecks_quote(self):
        key = self.live_stop()
        with self.assertRaises(ValidationError):
            self.t.trailing_stoploss(key, trail_amount=2)
        with self.assertRaises(ValidationError):
            self.t.trailing_stoploss(key, trail_amount=2, paper_price=110, confirm_live=True)
        def quote(price):
            return dict(ltp=price, last_trade_time=self.now)
        with patch.object(self.t, "get_cached_tick", side_effect=[quote(110), quote(101), quote(110), quote(109)]):
            self.assertIsNone(self.t.trailing_stoploss(key, trail_amount=2, confirm_live=True))
            self.conn.request.assert_not_called()
            self.assertEqual(self.t.trailing_stoploss(key, trail_amount=2, confirm_live=True), key)
        self.conn.request.assert_called_once()
        method, _, body, _ = self.conn.request.call_args.args
        data = json.loads(body)
        self.assertEqual((method, data["order_id"], data["stoploss"], data["price"]), ("PUT", key, "107", "106"))

    def test_trailing_live_stale_and_partial(self):
        from breezex import StaleQuoteError
        key = self.live_stop()
        tick = dict(ltp=110, last_trade_time=self.now)
        with patch.object(self.t, "get_cached_tick", side_effect=[tick, None, tick]):
            with self.assertRaises(StaleQuoteError):
                self.t.trailing_stoploss(key, trail_amount=2, confirm_live=True)
            self.login.return_value[0].update(status="Partially Executed", pending_quantity="1")
            with self.assertRaises(ValidationError):
                self.t.trailing_stoploss(key, trail_amount=2, confirm_live=True)
        self.conn.request.assert_not_called()

    def test_paper_partial_exit(self):
        self.place(quantity=5, paper_price=100)
        key = self.t.exit_position("reliance", price=104, quantity=2, paper_price=105)
        self.assertEqual(self.t.get_execution_price(key), 105)
        with self.assertRaises(ValidationError):
            self.t.exit_position("RELIANCE", price=104, quantity=4)
        final = self.t.exit_position("RELIANCE", price=103, paper_price=104)
        order = self.t.get_paper_order(final)["order"]
        self.assertEqual((order.transaction_type, order.quantity), ("SELL", 3))
        self.assertEqual(self.t.exit_all_positions({}), {})
        with self.assertRaises(ValidationError):
            self.t.exit_position("RELIANCE", price=103)
        self.login.assert_not_called()
        self.http.assert_not_called()

    def test_pending_exit(self):
        self.place(paper_price=100)
        stop = self.stop(paper_price=110)
        with self.assertRaises(ValidationError):
            self.t.exit_position("RELIANCE", price=102, paper_price=103)
        self.t.cancel_order(stop)
        key = self.t.exit_position("RELIANCE", price=105, paper_price=103)
        self.assertEqual(self.t.get_order_status(key), "OPEN")
        with self.assertRaises(ValidationError):
            self.t.modify_order(key, quantity=10)
        with self.assertRaises(ValidationError):
            self.t.exit_position("RELIANCE", price=102)
        self.t.cancel_order(key)
        self.assertTrue(self.t.exit_position("RELIANCE", price=102, paper_price=103))

    def test_paper_bulk_exit(self):
        future = "NIFTY 29 DEC 2026 FUT"
        self.place(paper_price=100)
        self.place(tradingsymbol=future, exchange="NFO", transaction_type="SELL", quantity=65, paper_price=110)
        prices = {"RELIANCE": 105, future: 101}
        with self.assertRaises(ValidationError):
            self.t.exit_all_positions({"RELIANCE": 105})
        with self.assertRaises(ValidationError):
            self.t.exit_all_positions(prices, paper_prices={"RELIANCE": 106, future: 99.01})
        self.assertEqual(len(self.t.get_tradebook()), 2)
        keys = self.t.exit_all_positions(prices, paper_prices={"RELIANCE": 106, future: 100})
        self.assertEqual(self.t.get_paper_order(keys[future])["order"].transaction_type, "BUY")
        self.assertEqual(self.t.exit_all_positions({}), {})

    def exit_setup(self, rows):
        self.live()
        self.t._session.token = "issued"
        def read(path, data, headers, **kwargs):
            return rows if path == "portfoliopositions" else []
        self.login.side_effect = read

    def cash_position(self):
        return dict(exchange_code="NSE", product_type="Cash", stock_code="RELIND", action="Buy", quantity="5")

    def option_position(self):
        return dict(exchange_code="NFO", product_type="Options", stock_code="NIFTY", action="Sell",
                    quantity="65", expiry_date="29-Dec-2026", strike_price="25000", right="Call")

    def test_live_exit_signed(self):
        self.exit_setup([self.cash_position()])
        key = self.t.exit_position("RELIANCE", quantity=2, price=110, confirm_live=True)
        self.assertEqual(key, "123ABC")
        method, path, body, headers = self.conn.request.call_args.args
        self.assertEqual((method, path), ("POST", "/breezeapi/api/v1/squareoff"))
        self.assertEqual(json.loads(body), dict(exchange_code="NSE", product_type="cash", stock_code="RELIND",
                         quantity="2", action="sell", order_type="limit", price="110", validity="day"))
        digest = sha256((headers["X-Timestamp"] + body + "secret").encode()).hexdigest()
        self.assertEqual(headers["X-Checksum"], "token " + digest)
        self.conn.request.assert_called_once()

    def test_live_option_exit(self):
        self.exit_setup([self.cash_position(), self.option_position()])
        keys = self.t.exit_all_positions({"NIFTY 29 DEC 2026 25000 CALL": 102}, exchange="NFO", confirm_live=True)
        self.assertEqual(list(keys.values()), ["123ABC"])
        data = json.loads(self.conn.request.call_args.args[2])
        self.assertEqual((data["right"], data["action"], data["quantity"]), ("call", "buy", "65"))

    def test_exit_guards(self):
        self.exit_setup([self.cash_position()])
        for params in ({}, dict(confirm_live=1), dict(confirm_live=True, paper_price=110)):
            with self.assertRaises(ValidationError):
                self.t.exit_position("RELIANCE", price=110, **params)
        self.login.assert_not_called()
        with self.assertRaises(ValidationError):
            self.t.exit_position("RELIANCE", price=110, quantity=6, confirm_live=True)
        self.conn.request.assert_not_called()

    def test_exit_recheck(self):
        self.exit_setup([])
        self.login.side_effect = [[self.cash_position()], [], [dict(self.cash_position(), quantity="3")]]
        with self.assertRaises(ValidationError):
            self.t.exit_position("RELIANCE", price=102, confirm_live=True)
        self.login.side_effect = [[self.cash_position()], [dict(stock_code="RELIND", status="Ordered")]]
        with self.assertRaises(ValidationError):
            self.t.exit_position("RELIANCE", price=102, confirm_live=True)
        self.conn.request.assert_not_called()

    def test_exit_unknown(self):
        self.exit_setup([self.cash_position()])
        self.response.read.side_effect = TimeoutError()
        for _ in range(2):
            with self.assertRaises(OrderOutcomeUnknown):
                self.t.exit_position("RELIANCE", price=110, confirm_live=True)
        self.conn.request.assert_called_once()

    def test_exit_batch_interrupted(self):
        from breezex import BatchExitError
        self.exit_setup([self.cash_position(), self.option_position()])
        self.response.read.side_effect = [self.response.read.return_value, TimeoutError()]
        option = "NIFTY 29 DEC 2026 25000 CALL"
        with self.assertRaises(BatchExitError) as caught:
            self.t.exit_all_positions({"RELIANCE": 101, option: 100}, confirm_live=True)
        self.assertEqual(caught.exception.submitted, {"RELIANCE": "123ABC"})
        self.assertEqual(caught.exception.failed_symbol, option)
        self.assertIsInstance(caught.exception.cause, OrderOutcomeUnknown)
        self.assertEqual(self.conn.request.call_count, 2)

    def test_cancel_batch_paper(self):
        filled = self.place(paper_price=99)
        stop = self.stop(paper_price=110)
        target = self.target(paper_price=101)
        future = self.place(tradingsymbol="NIFTY 29 DEC 2026 FUT", exchange="NFO", quantity=65)
        self.assertEqual(self.t.cancel_all_orders(exchange="NFO", tradingsymbol="RELIANCE"), [])
        self.assertEqual(self.t.cancel_all_orders(tradingsymbol=" reliance "), [stop, target])
        self.assertEqual(self.t.get_order_status(future), "OPEN")
        self.assertEqual(self.t.cancel_all_orders(), [future])
        self.assertEqual(self.t.cancel_all_orders(), [])
        self.assertEqual(self.t.get_order_status(filled), "FILLED")
        self.assertFalse(self.t._stream.ticks.paper.pending)
        for key in (stop, target, future):
            self.assertEqual(self.t.get_order_status(key), "CANCELLED")
        self.login.assert_not_called()
        self.http.assert_not_called()

    def test_cancel_batch_expiry_and_validation(self):
        key = self.place()
        for kw in (dict(exchange="BSE"), dict(tradingsymbol=" "), dict(confirm_live=True)):
            with self.assertRaises(ValidationError):
                self.t.cancel_all_orders(**kw)
        self.assertEqual(self.t.get_order_status(key), "OPEN")
        self.clock.return_value += timedelta(days=1)
        self.assertEqual(self.t.cancel_all_orders(), [])
        self.assertEqual(self.t.get_order_status(key), "EXPIRED")

    def batch_setup(self):
        first = self.live_open(quantity=2)
        template = self.login.return_value[0]
        rows = {}
        for key in (first, "SECOND", "THIRD"):
            if key != first:
                self.response.read.return_value = json.dumps({"Status":200, "Success":{"order_id":key}}).encode()
                self.place(quantity=2, confirm_live=True, idempotency_key=key)
            rows[key] = dict(template, order_id=key)
        self.conn.request.reset_mock()
        self.login.reset_mock()
        self.login.side_effect = lambda path, data, headers, **kw: [rows[data["order_id"]]]
        self.response.read.side_effect = lambda: json.dumps({"Status":200, "Success":{
            "order_id":json.loads(self.conn.request.call_args.args[2])["order_id"]}}).encode()
        return rows

    def test_cancel_batch_live(self):
        rows = self.batch_setup()
        rows["SECOND"].update(status="Executed", pending_quantity="0")
        rows["THIRD"].update(status="Partially Executed", pending_quantity="1")
        self.assertEqual(self.t.cancel_all_orders(confirm_live=True, exchange="NFO"), [])
        self.login.assert_not_called()
        self.assertEqual(self.t.cancel_all_orders(confirm_live=True), ["123ABC", "THIRD"])
        self.assertEqual(self.t.cancel_all_orders(confirm_live=True), [])
        self.assertEqual([c.args[0] for c in self.conn.request.call_args_list], ["DELETE", "DELETE"])
        self.assertEqual(self.t.get_order_status("SECOND"), "FILLED")

    def test_cancel_batch_ambiguous(self):
        from breezex import BatchCancellationError
        self.batch_setup()
        self.response.read.side_effect = [b'{"Status":200,"Success":{"order_id":"123ABC"}}', TimeoutError()]
        with self.assertRaises(BatchCancellationError) as caught:
            self.t.cancel_all_orders(confirm_live=True)
        error = caught.exception
        self.assertEqual(error.acknowledged, ["123ABC"])
        self.assertEqual(error.failed_order_id, "SECOND")
        self.assertEqual(error.unattempted, ["THIRD"])
        self.assertIsInstance(error.cause, OrderOutcomeUnknown)
        self.assertEqual(self.conn.request.call_count, 2)
        with self.assertRaises(ValidationError):
            self.t.cancel_order("SECOND", confirm_live=True)

    def test_cancel_batch_guards(self):
        self.batch_setup()
        for value in (False, 1, "yes"):
            with self.assertRaises(ValidationError):
                self.t.cancel_all_orders(confirm_live=value)
        self.login.assert_not_called()
        with patch("breezex.requests.budget.acquire", side_effect=lambda: self.t.set_trading_mode("PAPER")):
            with self.assertRaises(ValidationError):
                self.t.cancel_all_orders(confirm_live=True)
        self.conn.request.assert_not_called()

    def test_cancel_batch_pacing(self):
        self.live_open()
        with patch("breezex.placement._writes", deque([1.] * 10)), \
             patch("breezex.placement.monotonic", side_effect=[1.5, 2.1]), \
             patch("breezex.placement.sleep") as delay:
            self.assertEqual(self.t.cancel_all_orders(confirm_live=True), ["123ABC"])
        delay.assert_called_once_with(.5)

    def test_duplicate_normalization_and_boundary(self):
        from breezex import DuplicateOrderError
        with patch("breezex.order_safety.monotonic", return_value=1) as clock:
            oid = self.place(paper_price=99)
            clock.return_value = 5.99
            with self.assertRaises(DuplicateOrderError) as error:
                self.place(tradingsymbol=" reliance ", price="100.00", transaction_type="buy",
                           product_type="delivery", paper_price=101)
            self.assertEqual(error.exception.order_id, oid)
            clock.return_value = 6
            self.assertNotEqual(self.place(), oid)

    def test_idempotent_replay_and_conflict(self):
        key = self.place(idempotency_key="signal")
        self.t.cancel_order(key)
        with patch("breezex.order_safety.monotonic", return_value=10**9):
            self.assertEqual(self.place(idempotency_key="signal", paper_price=99), key)
        self.assertEqual(self.t.get_order_status(key), "CANCELLED")
        with self.assertRaises(ValidationError):
            self.place(idempotency_key="signal", quantity=2)
        for bad in (True, "", " leading", "bad\nkey", "a" * 129):
            with self.assertRaises(ValidationError):
                self.place(idempotency_key=bad)
        self.assertEqual(len(self.t._stream.ticks.paper.orders), 1)

    def test_keyed_helpers(self):
        target = self.target(idempotency_key="take")
        self.assertEqual(self.place(idempotency_key="take", transaction_type="SELL", quantity=2,
                                    price="105.00"), target)
        stop = self.stop(idempotency_key="protect")
        self.assertEqual(self.stop(idempotency_key="protect"), stop)
        with self.assertRaises(ValidationError):
            self.stop(idempotency_key="protect", trigger_price=101)

    def test_concurrent_live_key(self):
        from concurrent.futures import ThreadPoolExecutor
        self.live()
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: self.place(confirm_live=True, idempotency_key="signal"), range(16)))
        self.assertEqual(set(results), {"123ABC"})
        self.conn.request.assert_called_once()
        self.assertNotIn("signal", self.conn.request.call_args.args[2])

    def test_concurrent_unkeyed_paper(self):
        from concurrent.futures import ThreadPoolExecutor
        from breezex import DuplicateOrderError
        def submit(_):
            try:
                return self.place()
            except DuplicateOrderError as error:
                return error.order_id
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(len(set(pool.map(submit, range(16)))), 1)
        self.assertEqual(len(self.t._stream.ticks.paper.orders), 1)

    def test_uncertain_placement_blocks_new_keys_and_renewal(self):
        self.live()
        self.response.read.side_effect = TimeoutError()
        with self.assertRaises(OrderOutcomeUnknown):
            self.place(confirm_live=True, idempotency_key="uncertain")
        with patch("breezex.api.call"):
            self.t.renew_session("new")
        self.live()
        with patch("breezex.order_safety.monotonic", return_value=10**9):
            for key in ("uncertain", "different", None):
                with self.assertRaises(OrderOutcomeUnknown):
                    self.place(confirm_live=True, idempotency_key=key)
            with self.assertRaises(OrderOutcomeUnknown):
                self.place(confirm_live=True, price=101)
        self.conn.request.assert_called_once()

    def test_known_rejection_allows_retry(self):
        self.live()
        self.response.read.side_effect = [b'{"Status":400,"Error":"rejected"}', self.response.read.return_value]
        with self.assertRaises(BrokerError):
            self.place(confirm_live=True, idempotency_key="signal")
        self.assertEqual(self.place(confirm_live=True, idempotency_key="signal"), "123ABC")
        self.assertEqual(self.conn.request.call_count, 2)

    def test_replay_never_bypasses_confirmation(self):
        self.live()
        self.place(confirm_live=True, idempotency_key="signal")
        with self.assertRaises(ValidationError):
            self.place(idempotency_key="signal")
        self.t.set_trading_mode("PAPER")
        self.assertTrue(self.place(idempotency_key="signal").startswith("PAPER-"))
        self.conn.request.assert_called_once()

    def test_duplicate_partial_exit(self):
        from breezex import DuplicateOrderError
        self.place(quantity=4, paper_price=99)
        first = self.t.exit_position("RELIANCE", quantity=2, price=101, paper_price=101)
        with self.assertRaises(DuplicateOrderError) as error:
            self.t.exit_position("RELIANCE", quantity=2, price=101, paper_price=101)
        self.assertEqual(error.exception.order_id, first)
        self.assertEqual(len(self.t.get_tradebook()), 2)

    def test_ambiguous_error_body_is_not_a_rejection(self):
        self.live()
        self.response.read.return_value = b'{"Error":"unexpected failure"}'
        for _ in range(2):
            with self.assertRaises(OrderOutcomeUnknown):
                self.place(confirm_live=True)
        self.conn.request.assert_called_once()

    def test_interrupted_post_blocks_repeat(self):
        self.live()
        self.response.read.side_effect = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.place(confirm_live=True)
        with self.assertRaises(OrderOutcomeUnknown):
            self.place(confirm_live=True)
        self.conn.request.assert_called_once()
