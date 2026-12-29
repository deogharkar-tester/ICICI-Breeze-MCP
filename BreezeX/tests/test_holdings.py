from datetime import datetime
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, InvalidResponseError, MarketDataUnavailableError, ValidationError, api
from breezex.trading_calendar import IST
from checks._fixtures import fixture


class HoldingTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.enterContext(patch.object(api, "fetch", side_effect=AssertionError("Network")))
        self.client = BreezeX(api_key="a", api_secret="b", session_token="c", instrument_dir=root)
        self.data = [dict(stock_code="RELIND", quantity="5", demat_avail_quantity="2",
                          blocked_quantity="3"), dict(stock_code="NIFTYETF", quantity="2")]
        self.read = self.enterContext(patch.object(api, "holdings", return_value={"data": self.data}))
        self.quote = self.enterContext(patch.object(api, "quote"))

    def test_raw_and_normalized(self):
        self.assertEqual(self.client.get_holdings().to_dict("records")[0], self.data[0])
        self.assertEqual(self.client.get_holdings(" reliance ").to_dict("records"),
                         [dict(tradingsymbol="RELIANCE", quantity=5, trading_mode="LIVE")])
        self.assertEqual(self.client.get_holdings(mode="live").quantity.tolist(), [5, 2])
        self.quote.assert_not_called()

    def test_quote_mapping_and_filter(self):
        self.quote.return_value = {"data": [dict(exchange_code="NSE", stock_code="RELIND", ltp="102.10")]}
        self.assertEqual(self.client.get_holding_value("RELIANCE"), 510.50)
        self.assertEqual(self.quote.call_args.kwargs["symbol"], "RELIND")
        self.quote.assert_called_once()
        self.read.assert_called_once()
        self.assertEqual(self.client.get_trading_mode(), "PAPER")

    def test_total_and_rounding(self):
        self.assertEqual(self.client.get_holding_value(prices={"reliance": "1.001", "NIFTYETF": 2}), 9.01)
        self.quote.assert_not_called()

    def test_no_partial_value(self):
        with self.assertRaises(ValidationError):
            self.client.get_holding_value(prices={"RELIANCE": 10})
        self.quote.assert_not_called()
        self.quote.return_value = {"data": []}
        with self.assertRaises(MarketDataUnavailableError):
            self.client.get_holding_value("RELIANCE")

    def test_absent_and_empty(self):
        self.data.pop()
        self.assertEqual(self.client.get_holding_value("NIFTYETF"), 0)
        self.data.clear()
        self.assertEqual(self.client.get_holding_value(), 0)
        self.assertEqual(list(self.client.get_holdings(mode="LIVE")), ["tradingsymbol", "quantity", "trading_mode"])
        self.quote.assert_not_called()

    def test_paper_fills(self):
        with patch("breezex.trading_calendar._now", return_value=datetime(2026, 12, 28, 10, tzinfo=IST)):
            for side, qty in [("BUY", 5), ("SELL", 2), ("SELL", 4)]:
                self.client.place_order("RELIANCE", exchange="NSE", transaction_type=side,
                                        quantity=qty, order_type="LIMIT", price=100, paper_price=100)
                if qty == 2:
                    self.assertEqual(self.client.get_holding_value(mode="paper", prices={"RELIANCE": 101}), 303)
        self.assertTrue(self.client.get_holdings(mode="PAPER").empty)
        self.read.assert_not_called()
        self.quote.assert_not_called()

    def test_bad_inputs(self):
        for args in (dict(mode="OTHER"), dict(mode="PAPER"), dict(tradingsymbol=" "),
                     dict(prices={"A": 1, "a": 2}), dict(prices=[]),
                     *(dict(prices={"RELIANCE": p}) for p in (0, -1, True, "NaN", "inf", None))):
            with self.assertRaises(ValidationError):
                self.client.get_holding_value(**args)
        self.read.assert_not_called()

    def test_bad_broker_rows(self):
        for rows in (None, [None], [{}], self.data * 2,
                     *([dict(stock_code="RELIND", quantity=q)] for q in (None, -1, 0.1, "NaN", "inf"))):
            self.read.return_value = {"data": rows}
            with self.assertRaises(InvalidResponseError):
                self.client.get_holding_value()
        self.quote.assert_not_called()
