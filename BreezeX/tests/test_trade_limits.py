from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, InvalidResponseError, ValidationError, api
from breezex.trading_calendar import IST
from checks._fixtures import fixture


class TradeLimitTests(TestCase):
    def setUp(self):
        self.root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.clock = self.enterContext(patch("breezex.trading_calendar._now",
                                            return_value=datetime(2026, 12, 28, 10, tzinfo=IST)))
        self.enterContext(patch.object(api, "fetch", side_effect=AssertionError("Network")))
        self.submit = self.enterContext(patch("breezex.placement.submit", return_value="ORDER1"))
        self.t = self.new()
        self.row = dict(order_id="A", exchange_code="NSE", quantity=5, stock_code="RELIND",
                        product_type="Cash", status="Ordered", pending_quantity=5)

    def new(self, path=None):
        return BreezeX(api_key="a", api_secret="b", session_token="c",
                       instrument_dir=self.root, capital_db=path)

    def buy(self, symbol="RELIANCE", qty=1, price=100, **kwargs):
        live = self.t.get_trading_mode() == "LIVE"
        return self.t.place_order(symbol, exchange="NSE", transaction_type="BUY", quantity=qty,
                                  order_type="LIMIT", price=price, confirm_live=live,
                                  paper_price=None if live else 100, **kwargs)

    def future(self):
        live = self.t.get_trading_mode() == "LIVE"
        return self.t.place_order("NIFTY 29 DEC 2026 FUT", exchange="NFO", transaction_type="BUY",
                                  quantity=65, price=100, order_type="LIMIT", confirm_live=live,
                                  paper_price=None if live else 100)

    def live(self):
        self.t.set_trading_mode("LIVE", confirm_live=True)
        self.t._session.token = "issued"

    def test_pending_replay_and_cancel(self):
        self.t.set_trade_limits(1)
        oid = self.buy(price=90, idempotency_key="signal")
        self.assertEqual(self.buy(price=90, idempotency_key="signal"), oid)
        with self.assertRaisesRegex(ValidationError, "daily trades"):
            self.buy(qty=2)
        self.t.modify_order(oid, price=91, paper_price=100)
        self.assertEqual(self.t.check_trade_limits()["trades"], 1)
        self.t.cancel_order(oid)
        self.assertEqual(self.t.check_trade_limits()["trades"], 0)
        self.buy(qty=2)

    def test_position_limits_and_exit(self):
        self.t.set_position_limits(max_open_positions=1)
        self.buy()
        self.buy(qty=2)
        with self.assertRaisesRegex(ValidationError, "open positions"):
            self.future()
        self.t.exit_position("RELIANCE", price=100, paper_price=100)
        self.future()
        self.assertEqual(self.t.check_trade_limits()["open_positions"], 1)

    def test_pending_derivative_reserves_slot(self):
        self.t.set_trade_limits(3, max_open_positions=1)
        oid = self.t.place_order("NIFTY 29 DEC 2026 25000 CALL", exchange="NFO",
                                 transaction_type="BUY", order_type="LIMIT", quantity=65,
                                 price=90, paper_price=100)
        with self.assertRaisesRegex(ValidationError, "open positions"):
            self.buy()
        self.t.cancel_order(oid)
        self.buy()

    def test_rollover_keeps_open_position(self):
        self.t.set_trade_limits(1, max_open_positions=1)
        self.buy()
        self.clock.return_value += timedelta(days=1)
        status = self.t.check_trade_limits()
        self.assertEqual((status["trades"], status["open_positions"]), (0, 1))
        with self.assertRaisesRegex(ValidationError, "open positions"):
            self.future()

    def test_settings_and_modes(self):
        path = Path(self.root) / "limits.db"
        t = self.new(path)
        t.set_trade_limits(3, max_open_positions=2)
        t.set_position_limits(1)
        t.set_trade_limits(4)
        t.set_trade_limits(9, mode="LIVE")
        status = self.new(path).check_trade_limits()
        self.assertEqual((status["max_trades"], status["max_open_positions"]), (4, 1))
        self.assertEqual(self.t.check_trade_limits()["max_trades"], None)

    def test_invalid(self):
        for value in (0, -1, True, 1.5, "1", None):
            for method in (self.t.set_trade_limits, self.t.set_position_limits):
                with self.assertRaises(ValidationError):
                    method(value)
        with self.assertRaises(ValidationError):
            self.t.set_trade_limits(1, mode="wrong")

    def test_concurrent(self):
        self.t.set_trade_limits(1)
        def place(qty):
            try:
                return self.buy(qty=qty)
            except ValidationError:
                return None
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(bool(key) for key in pool.map(place, (1, 2))), 1)

    def test_live_partial_and_pending(self):
        self.live()
        self.t.set_trade_limits(1)
        row = dict(self.row, status="Partially Executed and Cancelled", pending_quantity=0,
                   cancelled_quantity=3, executed_quantity=2)
        with patch.object(api, "orders", side_effect=[{"data": [row]}, {"data": []}]):
            with self.assertRaisesRegex(ValidationError, "daily trades"):
                self.buy()
        self.submit.assert_not_called()

    def test_live_open_pending(self):
        self.live()
        self.t.set_position_limits(1)
        with (patch.object(api, "orders", side_effect=[{"data": [self.row]}, {"data": []}]),
              patch.object(api, "positions", return_value={"data": []})):
            with self.assertRaisesRegex(ValidationError, "open positions"):
                self.future()
        self.submit.assert_not_called()

    def test_live_lag(self):
        self.live()
        self.t.set_trade_limits(2)
        with patch.object(api, "orders", return_value={"data": []}):
            self.assertEqual(self.buy(), "ORDER1")
            with self.assertRaisesRegex(ValidationError, "missing"):
                self.buy(qty=2)
        self.submit.assert_called_once()

    def test_live_unknown_status(self):
        self.live()
        self.t.set_trade_limits(1)
        with patch.object(api, "orders", return_value={"data": [dict(self.row, status="unknown")]}):
            with self.assertRaises(InvalidResponseError):
                self.buy()
        self.submit.assert_not_called()
