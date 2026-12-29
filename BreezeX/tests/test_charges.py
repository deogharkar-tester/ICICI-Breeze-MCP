from datetime import datetime
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, MarketDataUnavailableError, ValidationError, api
from breezex.trading_calendar import IST
from checks._fixtures import fixture


class ChargesTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.enterContext(patch("breezex.trading_calendar._now",
                                return_value=datetime(2026, 12, 28, 10, tzinfo=IST)))
        self.enterContext(patch.object(api, "fetch", side_effect=AssertionError("Network")))
        self.t = BreezeX(api_key="a", api_secret="b", session_token="c", instrument_dir=root)
        self.args = dict(transaction_type="BUY", quantity=100, price=100, brokerage=10,
                         exchange_pct=0.02, sebi_pct=0.001, stt_pct=0, stamp_duty_pct=0.01, gst_pct=18)

    def test_breakdown(self):
        self.assertEqual(self.t.calculate_charges(**self.args), dict(turnover=10000, brokerage=10,
            exchange_fee=2, sebi_fee=0.1, stt=0, stamp_duty=1, gst=2.18, other_charges=0, total_charges=15.28))

    def test_sell(self):
        fees = self.t.calculate_charges(**(self.args | dict(transaction_type="sell", stt_pct=0.1, other_charges=2)))
        self.assertEqual((fees["stamp_duty"], fees["stt"], fees["total_charges"]), (0, 10, 26.28))

    def test_rounding(self):
        fees = self.t.calculate_charges(**(self.args | dict(brokerage="1.005")))
        self.assertEqual(fees["brokerage"], 1.01)

    def test_bad_inputs(self):
        for args in (dict(quantity=True), dict(quantity=1.5), dict(price=0), dict(brokerage=-1),
                     dict(exchange_pct="NaN"), dict(transaction_type="B"), dict(gst_pct=101)):
            with self.assertRaises(ValidationError):
                self.t.calculate_charges(**(self.args | args))
        for value in (True, -1, None, {}, "Infinity"):
            with self.assertRaises(ValidationError):
                self.t.get_net_pnl(mode="LIVE", charges=value)

    def test_partial_and_full(self):
        self.t.place_order("RELIANCE", exchange="NSE", transaction_type="BUY", quantity=5,
                           price=100, order_type="LIMIT", paper_price=100)
        self.t.exit_position("RELIANCE", quantity=2, price=102, paper_price=102)
        self.assertEqual(self.t.get_net_pnl("RELIANCE", charges="1.25", prices={"RELIANCE": 103}), 11.75)
        with self.assertRaises(MarketDataUnavailableError):
            self.t.get_net_pnl(charges=0)
        self.t.exit_position("RELIANCE", price=99, paper_price=99)
        self.assertEqual(self.t.get_net_pnl(charges=self.t.calculate_charges(**self.args)), -14.28)

    def test_live_scope(self):
        with patch.object(self.t, "get_realized_pnl", return_value=2.5) as realized, \
             patch.object(self.t, "get_unrealized_pnl", return_value=-1.2) as unrealized:
            self.assertEqual(self.t.get_net_pnl("RELIANCE", exchange="NSE", mode="LIVE", charges=1), 0.3)
            for method in (realized, unrealized):
                self.assertEqual(method.call_args.args, ("RELIANCE",))
                self.assertEqual(method.call_args.kwargs["mode"], "LIVE")
                self.assertEqual(method.call_args.kwargs["exchange"], "NSE")
