import json
from datetime import datetime
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, InvalidResponseError, ValidationError, api
from breezex.trading_calendar import IST
from checks._fixtures import fixture


class MarginTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.enterContext(patch("breezex.trading_calendar._now",
                                return_value=datetime(2026, 12, 28, 10, tzinfo=IST)))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Network")))
        self.client = BreezeX(api_key="a", api_secret="b", session_token="c", instrument_dir=root)
        self.http = self.enterContext(patch.object(api, "HTTPSConnection"))
        self.conn = self.http.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200
        self.client._session.token = "issued"
        self.margin = dict(span_margin_required="12500.50", non_span_margin_required="10.05")

    def reply(self, data):
        self.response.read.return_value = json.dumps({"Success": data, "Status": 200}).encode()

    def required(self, **kwargs):
        args = dict(tradingsymbol="NIFTY 29 DEC 2026 25000 PUT", exchange="NFO",
                    transaction_type="SELL", quantity=65, price=100)
        return self.client.get_margin_required(**(args | kwargs))

    def test_signed_calculation_only(self):
        self.reply(self.margin)
        self.assertEqual(self.required(), 12510.55)
        self.conn.request.assert_called_once()
        method, url, body, headers = self.conn.request.call_args.args
        self.assertEqual((method, url), ("POST", "/breezeapi/api/v1/margincalculator"))
        self.assertIn("X-Checksum", headers)
        payload = json.loads(body)
        self.assertEqual(payload["exchange_code"], "NFO")
        leg, = payload["list_of_positions"]
        self.assertEqual((leg["stock_code"], leg["expiry_date"], leg["strike_price"],
                          leg["right"], leg["action"], leg["quantity"], leg["price"]),
                         ("NIFTY", "29-Dec-2026", "25000", "put", "sell", "65", "100"))
        self.assertEqual(self.client.get_trading_mode(), "PAPER")
        with self.assertRaises(ValidationError):
            api.query("margincalculator")

    def test_future(self):
        self.reply(self.margin)
        self.required(tradingsymbol="NIFTY 29 DEC 2026 FUT")
        leg = json.loads(self.conn.request.call_args.args[2])["list_of_positions"][0]
        self.assertEqual((leg["product"], leg["right"], leg["strike_price"]), ("futures", "others", "0"))

    def test_available(self):
        data = dict(amount_allocated="50000", block_by_trade="100.15", cash_limit=999999, isec_margin=400)
        self.reply(data)
        self.assertEqual(self.client.get_available_margin("nse"), 49899.85)
        method, url, body, _ = self.conn.request.call_args.args
        self.assertEqual((method, url, json.loads(body)), ("GET", "/breezeapi/api/v1/margin", {"exchange_code": "NSE"}))
        self.assertEqual(self.client.get_margins(), data)

    def test_paper(self):
        self.assertEqual(self.required(mode="PAPER", paper_margin=self.margin), 12510.55)
        self.assertEqual(self.required(mode="paper", transaction_type="BUY"), 6500)
        self.assertEqual(self.client.get_available_margin(mode="PAPER", paper_margin={
            "amount_allocated": 20, "block_by_trade": 21}), 0)
        self.http.assert_not_called()

    def test_delivery(self):
        args = dict(tradingsymbol="RELIANCE", exchange="NSE", quantity=3, price="100.10")
        self.assertEqual(self.required(**args, transaction_type="BUY"), 300.30)
        with self.assertRaises(ValidationError):
            self.required(**args)
        self.http.assert_not_called()

    def test_bad_input_is_local(self):
        for args in (dict(quantity=64), dict(price=100.01), dict(mode="PAPER"),
                     dict(mode="bad"), dict(paper_margin=self.margin),
                     dict(mode="PAPER", tradingsymbol="NIFTY 29 DEC 2026 FUT")):
            with self.assertRaises(ValidationError):
                self.required(**args)
        for args in (dict(exchange="BSE"), dict(mode="PAPER"), dict(paper_margin={})):
            with self.assertRaises(ValidationError):
                self.client.get_available_margin(**args)
        self.http.assert_not_called()

    def test_bad_calculator_response(self):
        for data in ([], {}, dict(span_margin_required="100"), dict(self.margin, span_margin_required=-1),
                     dict(self.margin, non_span_margin_required="NaN")):
            self.reply(data)
            with self.assertRaises(InvalidResponseError):
                self.required()

    def test_missing_available_fields(self):
        self.reply({"cash_limit": 100000})
        with self.assertRaises(InvalidResponseError):
            self.client.get_available_margin()
