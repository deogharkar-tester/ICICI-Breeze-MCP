from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, BreezeXError, ValidationError


class CapitalTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("breezex.api.fetch", side_effect=AssertionError("Broker access")))
        self.client = self.new()

    def new(self, path=None):
        return BreezeX(api_key="a", api_secret="b", session_token="c", auto_refresh=False,
                       instrument_dir=self.root, capital_db=path)

    def test_replace_release_and_size(self):
        t = self.client
        self.assertEqual(t.allocate_capital(" Swing ", 40000, total_capital=100000), 60000)
        self.assertEqual(t.allocate_capital("swing", 40000), 60000)
        t.allocate_capital("Breakout", 25000)
        self.assertEqual(t.get_used_capital(), 65000)
        self.assertEqual(t.calculate_quantity(t.get_used_capital("SWING"), 1, 200, 180), 20)
        self.assertEqual(t.allocate_capital("swing", 30000), 45000)
        self.assertEqual(t.allocate_capital("swing", 0), 75000)
        self.assertEqual(t.get_used_capital("swing"), 0)

    def test_rejection_is_atomic(self):
        for t in (self.client, self.new(self.root / "ledger.db")):
            t.allocate_capital("a", 60, total_capital=100)
            t.allocate_capital("b", 40)
            with self.assertRaises(ValidationError):
                t.allocate_capital("a", 61)
            with self.assertRaises(ValidationError):
                t.allocate_capital("b", 5, total_capital=64)
            self.assertEqual((t.get_available_capital(), t.get_used_capital("b")), (0, 40))
            self.assertEqual(t.allocate_capital("b", 5, total_capital=65), 0)

    def test_isolation(self):
        t = self.client
        t.allocate_capital("a", 10, total_capital=20)
        self.assertEqual(self.new().get_used_capital(), 0)
        t.set_trading_mode("LIVE", confirm_live=True)
        self.assertEqual(t.get_used_capital(), 0)
        t.allocate_capital("a", 50, total_capital=80)
        self.assertEqual(t.get_available_capital(mode="paper"), 10)
        self.assertEqual(t.get_available_capital(), 30)
        self.assertEqual(t.get_trading_mode(), "LIVE")

    def test_paise(self):
        t = self.client
        t.allocate_capital("a", Decimal("0.1"), total_capital="0.30")
        self.assertEqual(t.allocate_capital("b", 0.2), 0)
        self.assertEqual(t.get_used_capital(), 0.3)

    def test_invalid_inputs(self):
        t = self.client
        with self.assertRaises(ValidationError):
            t.allocate_capital("a", 100)
        with self.assertRaises(ValidationError):
            t.get_available_capital()
        for amount in (True, -1, "NaN", "Infinity", 1.005, None):
            with self.assertRaises(ValidationError):
                t.allocate_capital("a", amount, total_capital=100)
        for name in ("", " ", None, 3):
            with self.assertRaises(ValidationError):
                t.allocate_capital(name, 10, total_capital=100)
        with self.assertRaises(ValidationError):
            t.get_used_capital(mode="other")
        self.assertEqual(t.get_used_capital(), 0)

    def test_shared_file_and_modes(self):
        path = self.root / "ledger.db"
        self.new(path).allocate_capital("a", 50, total_capital=100)
        self.new(path).allocate_capital("a", 30, total_capital=70, mode="LIVE")
        self.assertEqual(self.new(path).get_used_capital(mode="LIVE"), 30)
        self.assertEqual(self.new(path).get_used_capital(), 50)

    def test_concurrent_reservations(self):
        path = self.root / "shared.db"
        self.new(path).allocate_capital("initial", 0, total_capital=100)
        barrier = Barrier(2)

        def reserve(name):
            t = self.new(path)
            barrier.wait(timeout=5)
            try:
                return t.allocate_capital(name, 60)
            except ValidationError:
                return None

        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(list(pool.map(reserve, ["a", "b"])), [40, None])
        self.assertEqual(self.new(path).get_used_capital(), 60)

    def test_storage_failure_no_memory_fallback(self):
        with self.assertRaises(BreezeXError):
            self.new(self.root).get_used_capital()
