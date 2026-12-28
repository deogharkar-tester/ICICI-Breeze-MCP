import unittest
from unittest.mock import patch, call

from breezex import (BreezeX, AuthenticationError, BreezeXError, ConfigurationError,
                     NetworkError, RateLimitError, api, requests)

LOGIN = b'{"Success":{"session_token":"issued"}}'
DATA = b'{"Success":{"balance":7}}'


class RequestTests(unittest.TestCase):
    def setUp(self):
        self.budget = requests.RequestBudget()
        self.enterContext(patch.object(requests, "budget", self.budget))
        self.clock = self.enterContext(patch.object(requests, "time"))
        self.now = 0
        self.clock.monotonic.side_effect = lambda: self.now
        self.clock.sleep.side_effect = self.advance
        self.transport = self.enterContext(patch.object(api, "HTTPSConnection"))
        self.conn = self.transport.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200
        self.client = self.make_client(timeout=4)

    def advance(self, seconds):
        self.now += seconds

    def make_client(self, **kwargs):
        return BreezeX(auto_refresh=False, api_key="app", api_secret="secret", session_token="login", **kwargs)

    def test_retry_and_reuse(self):
        self.response.read.side_effect = [TimeoutError(), LOGIN, b'{"Status":502}', DATA]
        self.assertEqual(self.client.get_funds(), {"balance": 7})
        self.assertEqual(self.clock.sleep.call_args_list, [call(0.5), call(0.5)])
        self.assertEqual(len(self.budget.times), 4)
        self.assertEqual(self.conn.close.call_count, 4)
        for attempt in self.transport.call_args_list:
            self.assertEqual(attempt.kwargs["timeout"], 4)

    def test_retry_exhaustion(self):
        self.response.read.side_effect = TimeoutError("PRIVATE")
        with self.assertRaises(NetworkError) as caught:
            self.client.get_funds()
        self.assertNotIn("PRIVATE", str(caught.exception))
        self.assertEqual(self.conn.request.call_count, 3)
        self.assertEqual(self.clock.sleep.call_args_list, [call(0.5), call(1)])

    def test_limiter(self):
        self.response.read.side_effect = [LOGIN, DATA, LOGIN, DATA]
        self.budget.minute = 2
        self.budget.day = 4
        self.client.get_funds()
        self.make_client().get_funds()
        self.clock.sleep.assert_called_once_with(60)
        with self.assertRaises(RateLimitError):
            self.client.get_funds()
        self.now = 86400
        self.budget.acquire()
        self.assertEqual(len(self.budget.times), 3)

    def test_retry_after(self):
        self.response.status = 429
        self.response.getheader.return_value = "10"
        self.response.read.return_value = b"busy"
        for _ in range(2):
            with self.assertRaises(RateLimitError):
                self.client.get_funds()
        self.assertEqual(self.conn.request.call_count, 1)
        self.advance(10)
        self.budget.acquire()

    def test_no_retry_on_rejection_or_invalid_payload(self):
        self.response.read.side_effect = [LOGIN, b'{"Status":500,"Error":"Invalid stock"}',
                                          b'{"Success":"PRIVATE"}', b'{"Status":403}']
        for error in (BreezeXError, BreezeXError, AuthenticationError):
            with self.assertRaises(error):
                self.client.get_funds()
        self.clock.sleep.assert_not_called()
        self.assertEqual(self.conn.request.call_count, 4)

    def test_settings(self):
        for options in ({"timeout": 0}, {"timeout": float("nan")}, {"max_retries": -1},
                        {"max_retries": 6}, {"max_retries": True}):
            with self.assertRaises(ConfigurationError):
                self.make_client(**options)

    def test_empty_order_window_only(self):
        self.response.read.side_effect = [
            LOGIN, b'{"Status":200,"Success":null,"Error":"No Data Found"}',
            b'{"Status":403,"Success":null,"Error":"No Data Found"}']
        self.assertTrue(self.client.get_orderbook().empty)
        with self.assertRaises(AuthenticationError):
            self.client.get_orderbook()

    def test_order_rejection_is_not_empty(self):
        self.response.read.side_effect = [LOGIN, b'{"Status":200,"Error":"Invalid date"}']
        with self.assertRaises(BreezeXError):
            self.client.get_orderbook()
