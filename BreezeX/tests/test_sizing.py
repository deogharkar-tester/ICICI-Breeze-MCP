from datetime import datetime
from decimal import Decimal, localcontext
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, InvalidInstrumentMasterError, ValidationError
from breezex.trading_calendar import IST
from checks._fixtures import fixture


class SizingTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.clock = self.enterContext(patch("breezex.trading_calendar._now",
                                            return_value=datetime(2026, 12, 28, 10, tzinfo=IST)))
        self.enterContext(patch("breezex.api.fetch", side_effect=AssertionError("Network")))
        self.t = BreezeX(api_key="a", api_secret="b", session_token="c", instrument_dir=root)
        self.args = dict(capital=100000, risk_percent=1, entry_price=100, stop_loss=95)

    def test_simple_and_short(self):
        self.assertEqual(self.t.calculate_quantity(100000, 1, 200, 180), 50)
        self.assertEqual(self.t.calculate_quantity(100000, 1, 180, 200, transaction_type="SELL"), 50)
        self.assertEqual(self.t.calculate_quantity(**self.args, tradingsymbol="reliance"), 200)

    def test_fractional_boundary(self):
        with localcontext() as ctx:
            ctx.prec = 4
            self.assertEqual(self.t.calculate_quantity("1000.00", Decimal("0.3"), "10.10", "10.07"), 100)
            self.assertEqual(self.t.calculate_quantity("999.99", "0.3", "10.10", "10.07"), 99)

    def test_cost_buffer(self):
        self.assertEqual(self.t.calculate_quantity(**self.args, cost_per_unit="0.50"), 181)
        self.assertEqual(self.t.calculate_lots(**self.args, lot_size=65, cost_per_unit="0.50"), 2)

    def test_listed_lots(self):
        for suffix in ("25000 CALL", "25000 PUT", "FUT"):
            args = dict(self.args, tradingsymbol="NIFTY 29 DEC 2026 " + suffix)
            self.assertEqual(self.t.calculate_lots(**args), 3)
            self.assertEqual(self.t.calculate_quantity(**args), 195)

    def test_floor_and_zero(self):
        for amount in (1, 32499, 32500, 32501, 65000, 99999):
            args = dict(self.args, capital=amount, lot_size=65)
            lots = self.t.calculate_lots(**args)
            self.assertEqual(self.t.calculate_quantity(**args), lots * 65)
            self.assertLessEqual(lots * 32500, amount)
            self.assertGreater((lots + 1) * 32500, amount)
        self.assertEqual(self.t.calculate_quantity(1, 1, 100, 99), 0)

    def test_reject_invalid_arguments(self):
        for field, bad in dict(capital=[0, True, -1, "Infinity"], risk_percent=[0, -1, 101, "NaN"],
                               entry_price=[False, -1, 0, 95], stop_loss=[100, "bad", 0],
                               lot_size=[0, False, -1, 1.1], transaction_type=["SELL", "X"],
                               cost_per_unit=[-1, True]).items():
            for value in bad:
                with self.subTest(field=field, value=value), self.assertRaises(ValidationError):
                    self.t.calculate_quantity(**(self.args | {field: value}))
        with self.assertRaises(ValidationError):
            self.t.calculate_lots(**self.args)

    def test_symbol_validation(self):
        name = "NIFTY 29 DEC 2026 25000 CALL"
        for overrides in (dict(tradingsymbol="NIFTY"), dict(tradingsymbol=name, lot_size=65),
                          dict(tradingsymbol=name, stop_loss=95.01), dict(tradingsymbol="RELIANCE")):
            with self.assertRaises(ValidationError):
                self.t.calculate_lots(**(self.args | overrides))
        self.clock.return_value = datetime(2026, 12, 30, 10, tzinfo=IST)
        with self.assertRaises(ValidationError):
            self.t.calculate_lots(**self.args, tradingsymbol=name)

    def test_manual_sizing_independent_of_master_and_mode(self):
        self.t.set_trading_mode("LIVE", confirm_live=True)
        with patch.object(self.t, "get_instrument_status", return_value={"fresh": False}):
            with self.assertRaises(InvalidInstrumentMasterError):
                self.t.calculate_quantity(**self.args, tradingsymbol="RELIANCE")
            self.assertEqual(self.t.calculate_lots(**self.args, lot_size=65), 3)
        self.assertEqual(self.t.get_trading_mode(), "LIVE")
