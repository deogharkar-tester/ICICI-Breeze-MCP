from datetime import datetime
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, InvalidResponseError, ValidationError, api
from breezex.trading_calendar import IST
from checks._fixtures import fixture


class PositionTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.enterContext(patch("breezex.trading_calendar._now",
                                return_value=datetime(2026, 12, 28, 10, tzinfo=IST)))
        self.enterContext(patch.object(api, "fetch", side_effect=AssertionError("Unexpected request")))
        self.client = BreezeX(api_key="a", api_secret="b", session_token="c", instrument_dir=root)
        self.cash = dict(stock_code="RELIND", exchange_code="NSE", product_type="CASH",
                         quantity="5", action="Buy")
        self.broker = self.enterContext(patch.object(api, "positions", return_value={"data": [self.cash]}))

    def order(self, side, units, price=100):
        return self.client.place_order("RELIANCE", exchange="NSE", transaction_type=side,
                                       quantity=units, order_type="LIMIT", price=price, paper_price=100)

    def test_legacy_raw_and_mode_isolation(self):
        self.assertEqual(self.client.get_positions().to_dict("records"), [self.cash])
        self.assertEqual(self.client.get_net_quantity("RELIANCE", mode="live"), 5)
        self.assertEqual(self.client.get_trading_mode(), "PAPER")
        self.assertEqual(self.client.get_net_quantity("RELIANCE"), 0)
        self.client.set_trading_mode("LIVE", confirm_live=True)
        self.assertEqual(self.client.get_net_quantity(" reliance "), 5)
        self.assertTrue(self.client.get_open_positions(mode="paper").empty)
        self.assertEqual(self.broker.call_count, 3)

    def test_pending_cancelled_and_flat(self):
        pending = self.order("BUY", 4, 90)
        self.assertTrue(self.client.get_positions(mode="PAPER").empty)
        self.client.cancel_order(pending)
        self.order("BUY", 5)
        self.order("SELL", 2)
        self.assertEqual(self.client.get_net_quantity("RELIANCE", exchange="nse"), 3)
        self.assertTrue(self.client.get_open_positions(exchange="NFO").empty)
        self.client.exit_position("RELIANCE", price=100, paper_price=100)
        self.assertEqual(self.client.get_positions(mode="PAPER").side.tolist(), ["FLAT"])
        self.assertTrue(self.client.get_open_positions().empty)
        self.broker.assert_not_called()

    def test_reversal_and_snapshot_isolation(self):
        self.order("BUY", 2)
        self.order("SELL", 5)
        snapshot = self.client.get_open_positions()
        self.assertEqual(snapshot.side.tolist(), ["SHORT"])
        snapshot.loc[0, "net_quantity"] = 99
        self.assertEqual(self.client.get_net_quantity("RELIANCE"), -3)
        self.broker.assert_not_called()

    def test_distinct_derivatives(self):
        base = dict(stock_code="NIFTY", exchange_code="NFO", product_type="OPTIONS",
                    expiry_date="2026-12-29", strike_price="25000", quantity="65", action="Sell")
        self.broker.return_value["data"] += [
            dict(base, right="Call"), dict(base, right="Put", action="Buy"),
            dict(base, product_type="FUTURES", quantity="-130")]
        frame = self.client.get_open_positions(mode="LIVE", exchange="nfo")
        self.assertEqual(dict(zip(frame.tradingsymbol, frame.net_quantity)), {
            "NIFTY 29 DEC 2026 25000 CALL": -65, "NIFTY 29 DEC 2026 25000 PUT": 65,
            "NIFTY 29 DEC 2026 FUT": -130})
        self.broker.assert_called_once()

    def test_flat_live(self):
        self.cash.update(quantity="0", action="")
        self.assertTrue(self.client.get_open_positions(mode="LIVE").empty)
        self.assertEqual(self.client.get_positions(mode="LIVE").side.tolist(), ["FLAT"])

    def test_invalid_arguments_before_read(self):
        for args in (dict(mode="invalid"), dict(exchange="BSE"), dict(mode=False)):
            with self.assertRaises(ValidationError):
                self.client.get_open_positions(**args)
        with self.assertRaises(ValidationError):
            self.client.get_net_quantity(" ")
        self.broker.assert_not_called()

    def test_invalid_or_ambiguous_broker_rows(self):
        for data in (None, [None], [dict(self.cash, action="?")], [dict(self.cash, quantity="-5")],
                     [dict(self.cash, quantity="NaN")], [dict(self.cash, quantity="1.2")]):
            self.broker.return_value = {"data": data}
            with self.assertRaises(InvalidResponseError):
                self.client.get_net_quantity("RELIANCE", mode="LIVE")
        self.broker.return_value = {"data": [self.cash, self.cash]}
        with self.assertRaises(ValidationError):
            self.client.get_open_positions(mode="LIVE")
