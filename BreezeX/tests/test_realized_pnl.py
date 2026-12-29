from datetime import datetime
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, InvalidResponseError, MarketDataUnavailableError, ValidationError, api
from breezex.trading_calendar import IST
from checks._fixtures import fixture


class RealizedTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.enterContext(patch("breezex.trading_calendar._now",
                                return_value=datetime(2026, 12, 28, 10, tzinfo=IST)))
        self.enterContext(patch.object(api, "fetch", side_effect=AssertionError("Network")))
        self.t = BreezeX(api_key="a", api_secret="b", session_token="c", instrument_dir=root)
        self.buy = dict(exchange_code="NSE", stock_code="RELIND", product_type="limit",
                        quantity="2", action="Buy", average_cost="100", order_id="A")
        self.sell = dict(self.buy, action="Sell", average_cost="105", order_id="B")
        self.entry = dict(exchange_code="NSE", stock_code="RELIND", action="B", executed_quantity="2",
                          execution_price="100", exchange_trade_id="11", exchange_trade_time="28-Dec-2026 09:30:00")
        self.exit = dict(self.entry, action="S", execution_price="105", exchange_trade_id="12",
                         exchange_trade_time="28-Dec-2026 09:31:00")

    def fill(self, side, qty, price):
        return self.t.place_order("RELIANCE", exchange="NSE", transaction_type=side,
                                  quantity=qty, price=price, order_type="LIMIT", paper_price=price)

    def live(self, *rows, **kwargs):
        with patch.object(api, "query", side_effect=[{"data": data} for data in rows]):
            return self.t.get_realized_pnl(mode="LIVE", exchange=kwargs.pop("exchange", "NSE"), **kwargs)

    def test_partial_and_flat(self):
        self.fill("BUY", 2, 100)
        self.fill("BUY", 3, 110)
        self.fill("SELL", 2, 108)
        self.assertEqual(self.t.get_realized_pnl(" reliance "), 4)
        self.assertEqual(self.t.get_unrealized_pnl("RELIANCE", prices={"RELIANCE": 105}), -3)
        self.fill("SELL", 3, 105)
        self.assertEqual(self.t.get_realized_pnl(exchange="nse"), 1)
        self.assertEqual(self.t.get_realized_pnl(exchange="NFO"), 0)
        self.assertEqual(self.t.get_unrealized_pnl(), 0)

    def test_short_reversal_and_reentry(self):
        self.fill("SELL", 2, 100)
        self.fill("BUY", 5, 105)
        self.assertEqual(self.t.get_realized_pnl(), -10)
        self.assertEqual(self.t.get_unrealized_pnl(prices={"RELIANCE": 110}), 15)
        self.fill("SELL", 3, 111)
        self.fill("BUY", 1, 110)
        self.assertEqual(self.t.get_realized_pnl(), 8)
        with self.assertRaises(MarketDataUnavailableError):
            self.t.get_unrealized_pnl()

    def test_pending_and_cancelled(self):
        self.fill("BUY", 1, 100)
        key = self.t.place_order("RELIANCE", exchange="NSE", quantity=1, transaction_type="SELL",
                                 price=110, order_type="LIMIT", paper_price=100)
        self.t.cancel_order(key)
        self.assertEqual(self.t.get_realized_pnl(), 0)

    def test_live_out_of_order(self):
        self.assertEqual(self.live([self.sell, self.buy], [self.exit], [self.entry], []), 10)
        self.assertEqual(self.t.get_realized_pnl(), 0)
        self.assertEqual(self.live([], [], exchange=None), 0)

    def test_live_split_execution(self):
        first = dict(self.entry, executed_quantity="1", execution_price="98")
        second = dict(first, exchange_trade_id="13", execution_price="102")
        self.assertEqual(self.live([self.buy, self.sell], [first, second], [self.exit], []), 10)

    def test_carry(self):
        with self.assertRaises(ValidationError):
            self.live([self.sell], [self.exit], [])
        self.assertEqual(self.live([self.sell], [self.exit], [], opening_positions={"RELIANCE": (2, 101)}), 8)

    def test_live_option(self):
        opt = dict(exchange_code="NFO", stock_code="NIFTY", product_type="Options",
                   expiry_date="29-Dec-2026", right="Call", strike_price="25000", quantity="65")
        entry = dict(self.entry, stock_code="NIFTY", exchange_code="NFO", executed_quantity="65")
        close = dict(self.exit, stock_code="NIFTY", exchange_code="NFO", executed_quantity="65")
        self.assertEqual(self.live([self.buy | opt, self.sell | opt], [entry], [close], [],
                                   exchange="NFO", tradingsymbol="NIFTY 29 DEC 2026 25000 CALL"), 325)

    def test_reject_uncertain_execution(self):
        for bad in (dict(executed_quantity="1"), dict(exchange_trade_time=self.entry["exchange_trade_time"]),
                    dict(exchange_trade_id="11"), dict(action="B"), dict(exchange_trade_time="bad")):
            with self.assertRaises(InvalidResponseError):
                self.live([self.buy, self.sell], [self.entry], [self.exit | bad], [])

    def test_validate_inputs(self):
        for args in (dict(exchange="BSE"), dict(mode="bad"), dict(opening_positions={}),
                     dict(mode="LIVE", opening_positions={"RELIANCE": (1, 0)})):
            with self.assertRaises(ValidationError):
                self.t.get_realized_pnl(**args)
