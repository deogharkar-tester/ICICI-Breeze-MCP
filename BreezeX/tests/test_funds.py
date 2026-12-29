from decimal import Decimal
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, InvalidResponseError, ValidationError, api
from checks.check_funds import FUNDS


class FundsTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(api, "fetch", side_effect=AssertionError("Unexpected request")))
        self.client = BreezeX(api_key="test", api_secret="test", session_token="test",
                              instrument_dir=root, auto_refresh=False)
        self.data = dict(FUNDS)
        self.read = self.enterContext(patch.object(api, "funds", return_value={"data": self.data}))

    def test_raw_and_bank_balance(self):
        self.assertEqual(self.client.get_funds(), FUNDS)
        self.assertEqual(self.client.get_balance(), 100000.0)
        self.assertEqual(self.client.get_available_funds(), 20000.0)
        self.assertEqual(self.read.call_count, 3)
        self.assertEqual(self.client.get_trading_mode(), "PAPER")

    def test_segments_and_fresh_reads(self):
        self.assertEqual(self.client.get_available_funds("nse"), 25000)
        self.assertEqual(self.client.get_available_funds("NFO"), 37499.47)
        self.data["block_by_trade_fno"] = 51000
        self.assertEqual(self.client.get_available_funds("NFO"), 0)
        self.assertEqual(self.read.call_count, 3)

    def test_paper_isolation(self):
        self.client.set_trading_mode("LIVE", confirm_live=True)
        paper = dict(mode="paper", paper_funds=FUNDS)
        self.assertEqual(self.client.get_balance(**paper), 100000)
        self.assertEqual(self.client.get_available_funds(**paper), 20000)
        self.assertEqual(self.client.get_available_funds("NFO", **paper), 37499.47)
        self.read.assert_not_called()
        self.assertEqual(self.client.get_trading_mode(), "LIVE")

    def test_decimal_rounding(self):
        self.data.update(allocated_equity=Decimal("10.105"), block_by_trade_equity="0.10")
        self.assertEqual(self.client.get_available_funds("NSE"), 10.01)
        self.data["unallocated_balance"] = 0
        self.assertEqual(self.client.get_available_funds(), 0.0)

    def test_bad_inputs_before_request(self):
        for kwargs in (dict(exchange="BSE"), dict(mode=None), dict(mode="PAPER"),
                       dict(mode="PAPER", paper_funds={}), dict(paper_funds=FUNDS)):
            with self.assertRaises(ValidationError):
                self.client.get_available_funds(**kwargs)
        with self.assertRaises(ValidationError):
            self.client.get_balance(mode="PAPER", paper_funds={"total_bank_balance": True})
        self.read.assert_not_called()

    def test_invalid_broker_data(self):
        for value in (None, [], {}, {"total_bank_balance": False},
                      *({"total_bank_balance": x} for x in ("", "NaN", "Infinity", "invalid", "1e100"))):
            self.read.return_value = {"data": value}
            with self.assertRaises(InvalidResponseError):
                self.client.get_balance()

    def test_no_assumed_block_or_allocation(self):
        for data in ({"allocated_fno": 500}, {"block_by_trade_fno": 0},
                     {"allocated_fno": 500, "block_by_trade_fno": -10}):
            self.read.return_value = {"data": data}
            with self.assertRaises(InvalidResponseError):
                self.client.get_available_funds("NFO")

    def test_broker_errors_propagate(self):
        self.read.side_effect = InvalidResponseError("Unavailable")
        with self.assertRaisesRegex(InvalidResponseError, "Unavailable"):
            self.client.get_available_funds()
