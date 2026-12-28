from dataclasses import FrozenInstanceError
from datetime import datetime
from decimal import Decimal
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, InvalidInstrumentMasterError, OrderPreview, ValidationError
from breezex.trading_calendar import IST
from checks._fixtures import fixture


class OrderTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.t = BreezeX(api_key="a", api_secret="b", session_token="c", instrument_dir=root)
        self.enterContext(patch("breezex.api.fetch", side_effect=AssertionError("Unexpected request")))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Network")))
        self.clock = self.enterContext(patch("breezex.trading_calendar._now",
                                            return_value=datetime(2026, 12, 28, 10, tzinfo=IST)))

    def preview(self, **updates):
        fields = dict(tradingsymbol=" reliance ", exchange="nse", transaction_type="buy",
                      quantity=1, price="123.10", order_type="limit")
        return self.t.validate_order(**(fields | updates))

    def test_cash(self):
        p = self.preview(product_type="delivery", validity="ioc", require_market_open=True)
        self.assertIsInstance(p, OrderPreview)
        self.assertEqual((p.stock_code, p.product_type, p.price), ("RELIND", "CASH", Decimal("123.10")))
        self.assertTrue(p.market_open)
        with self.assertRaises(FrozenInstanceError):
            p.quantity = 2

    def test_derivatives(self):
        opt = self.preview(tradingsymbol="NIFTY 29 DEC 2026 25000 CALL", exchange="NFO", quantity=130)
        self.assertEqual((opt.lot_size, opt.right, opt.strike), (65, "CE", 25000))
        self.assertEqual(opt.tick_size, Decimal(".05"))
        fut = self.preview(tradingsymbol="NIFTY 29 DEC 2026 FUT", exchange="NFO", quantity=65)
        self.assertEqual(fut.product_type, "FUTURES")
        self.assertIsNone(fut.strike)
        with self.assertRaises(ValidationError):
            self.preview(tradingsymbol=fut.tradingsymbol, exchange="NFO", quantity=64)

    def test_rejections(self):
        for field, values in dict(quantity=[True, 0, -1, 1.2, "3"], exchange=["NFO", "BSE"],
                                  product_type=["MARGIN", "INTRADAY", "OPTIONS", "BTST"],
                                  price=[False, float("inf"), "NaN", -10, 0, 100.01, None],
                                  order_type=["MARKET", "SL-M"], transaction_type=["SHORT"],
                                  validity=["GTC"], tradingsymbol=["NIFTY", "UNKNOWN"],
                                  trigger_price=[100], require_market_open=[1]).items():
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ValidationError):
                    self.preview(**{field: value})

    def test_stop_limit(self):
        for side, trigger in [("BUY", 123), ("SELL", 124)]:
            p = self.preview(order_type="SL", transaction_type=side, trigger_price=trigger)
            self.assertEqual(p.trigger_price, trigger)
            for bad in (None, 123.01, 124 if side == "BUY" else 123):
                with self.assertRaises(ValidationError):
                    self.preview(order_type="STOPLOSS", transaction_type=side, trigger_price=bad)
        with self.assertRaises(ValidationError):
            self.preview(order_type="SL", trigger_price=120, validity="IOC")

    def test_closed_and_expired(self):
        self.clock.return_value = datetime(2026, 12, 29, 17, tzinfo=IST)
        self.assertFalse(self.preview().market_open)
        with self.assertRaises(ValidationError):
            self.preview(require_market_open=True)
        with self.assertRaises(ValidationError):
            self.preview(tradingsymbol="NIFTY 29 DEC 2026 FUT", exchange="NFO", quantity=65)

    def test_missing_tick_or_stale_master(self):
        with self.assertRaises(InvalidInstrumentMasterError):
            self.preview(tradingsymbol="NIFTYETF")
        with patch.object(self.t, "get_instrument_status", return_value={"fresh": False}):
            with self.assertRaises(InvalidInstrumentMasterError):
                self.preview()

    def test_mode_isolation_and_reset(self):
        other = BreezeX(api_key="a", api_secret="b", session_token="c", auto_refresh=False)
        self.assertEqual(self.t.get_trading_mode(), "PAPER")
        self.assertEqual(self.t.set_trading_mode(" live ", confirm_live=True), "LIVE")
        self.assertEqual(other.get_trading_mode(), "PAPER")
        self.assertEqual(self.t.set_trading_mode("paper"), "PAPER")
        self.assertEqual(self.t.get_trading_mode(), "PAPER")

    def test_explicit_confirmation(self):
        for confirmation in (False, None, "True", 1, [], object()):
            with self.assertRaises(ValidationError):
                self.t.set_trading_mode("LIVE", confirm_live=confirmation)
            self.assertEqual(self.t.get_trading_mode(), "PAPER")
        for mode in ("", "REAL", None, 1, True, "paper/live"):
            with self.assertRaises(ValidationError):
                self.t.set_trading_mode(mode, confirm_live=True)
            self.assertEqual(self.t.get_trading_mode(), "PAPER")

    def test_preview_mode_snapshot(self):
        paper = self.preview()
        self.t.set_trading_mode("LIVE", confirm_live=True)
        live = self.preview()
        self.t.set_trading_mode("PAPER")
        self.assertEqual((paper.trading_mode, live.trading_mode), ("PAPER", "LIVE"))

    def test_live_checks_session_even_with_default_overridden(self):
        self.clock.return_value = datetime(2026, 12, 29, 17, tzinfo=IST)
        self.t.set_trading_mode("LIVE", confirm_live=True)
        with self.assertRaises(ValidationError):
            self.preview(require_market_open=False)
        self.t.set_trading_mode("PAPER")
        self.assertFalse(self.preview().market_open)

    def test_renewal_resets_only_on_success(self):
        self.t.set_trading_mode("LIVE", confirm_live=True)
        with patch("breezex.api.call", side_effect=ValidationError("rejected")):
            with self.assertRaises(ValidationError):
                self.t.renew_session("rejected")
        self.assertEqual(self.t.get_trading_mode(), "LIVE")
        with patch("breezex.api.call"):
            self.t.renew_session("replacement")
        self.assertEqual(self.t.get_trading_mode(), "PAPER")
