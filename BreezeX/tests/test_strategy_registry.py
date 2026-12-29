from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import TestCase
from unittest.mock import patch

from breezex import StrategyEngine, ValidationError


class StrategyRegistryTests(TestCase):
    def setUp(self):
        self.bot = StrategyEngine(timeframe=5)

    def test_create_offline(self):
        with (patch("socket.socket.connect", side_effect=AssertionError("network")),
              patch("breezex.config.resolve", side_effect=AssertionError("credentials")),
              patch("breezex.BreezeX.__init__", side_effect=AssertionError("broker"))):
            s = self.bot.create_strategy(" Demo ", " nifty ", exchange="index")
            self.assertEqual(s.symbol, "NIFTY")
            self.assertEqual(self.bot.get_strategy("demo"), s)
            self.bot.disable_strategy("demo")
            self.bot.enable_strategy("demo")
            self.bot.unregister_strategy("demo")

    def test_draft_registration(self):
        draft = self.bot.build_strategy("First", "NIFTY")
        self.assertEqual(self.bot.list_strategies(), [])
        self.bot.configure_strategy(timeframe=15)
        self.bot.register_strategy(draft)
        second = self.bot.create_strategy("Second", "NIFTY")
        self.bot.reset_strategy_config()
        self.assertEqual(self.bot.list_strategies(), [draft, second])
        self.assertEqual([s.config.timeframe for s in self.bot.list_strategies()], [5, 15])

    def test_duplicates_do_not_replace(self):
        original = self.bot.create_strategy("Alpha", "NIFTY")
        self.bot.disable_strategy("ALPHA")
        with self.assertRaises(ValidationError):
            self.bot.create_strategy(" alpha ", "BANKNIFTY")
        self.assertEqual(self.bot.get_strategy("Alpha"), original)
        self.assertEqual(self.bot.get_strategy_status("Alpha")["status"], "DISABLED")

    def test_atomic_update(self):
        old = self.bot.create_strategy("A", "NIFTY", exchange="INDEX")
        for change in (dict(mode="LIVE"), dict(timeframe=0), dict(exchange="BAD"), dict(foo=True)):
            with self.assertRaises(ValidationError):
                self.bot.update_strategy("A", symbol="OTHER", **change)
            self.assertEqual(self.bot.get_strategy("A"), old)
            self.assertEqual(self.bot.get_strategy_status("A")["revision"], 1)
        new = self.bot.update_strategy("a", symbol=" icicibank ", exchange="nse", trigger="tick")
        self.assertEqual((new.symbol, new.exchange, new.config.trigger), ("ICICIBANK", "NSE", "TICK"))
        self.assertEqual(old.symbol, "NIFTY")
        self.assertEqual(self.bot.get_strategy_config()["trigger"], "CANDLE_CLOSE")

    def test_lifecycle_revision(self):
        self.bot.create_strategy("A", "NIFTY")
        self.assertEqual(self.bot.get_strategy_status("A"), dict(name="A", status="REGISTERED", revision=1))
        self.bot.disable_strategy("A")
        self.bot.disable_strategy("A")
        self.bot.update_strategy("A", timeframe=10)
        self.bot.update_strategy("A", timeframe="10minute")
        self.assertEqual(self.bot.get_strategy_status("A"), dict(name="A", status="DISABLED", revision=3))
        self.assertEqual(self.bot.enable_strategy("A")["revision"], 4)
        self.assertEqual(self.bot.enable_strategy("A")["revision"], 4)

    def test_independent_instances_and_snapshots(self):
        draft = self.bot.create_strategy("A", "NIFTY")
        other = StrategyEngine()
        other.register_strategy(draft)
        other.disable_strategy("A")
        self.bot.list_strategies().clear()
        self.bot.get_strategy_status("A")["status"] = "DISABLED"
        self.assertEqual(self.bot.get_strategy_status("A")["status"], "REGISTERED")

    def test_unregister_and_reuse(self):
        self.bot.create_strategy("A", "NIFTY")
        self.bot.disable_strategy("A")
        saved = self.bot.unregister_strategy("a")
        self.assertEqual(self.bot.list_strategies(), [])
        self.bot.register_strategy(saved)
        self.assertEqual(self.bot.get_strategy_status("A")["revision"], 1)

    def test_bad_input(self):
        with self.assertRaises(ValidationError):
            self.bot.register_strategy({"name": "A"})
        for action in (self.bot.get_strategy, self.bot.update_strategy, self.bot.get_strategy_status,
                       self.bot.enable_strategy, self.bot.disable_strategy, self.bot.unregister_strategy):
            for name in (None, " ", "missing"):
                with self.assertRaises(ValidationError):
                    action(name)
        self.assertEqual(self.bot.list_strategies(), [])

    def test_concurrent_duplicate(self):
        gate = Barrier(4, timeout=5)
        def create(name):
            gate.wait()
            try:
                self.bot.create_strategy(name, "NIFTY")
                return True
            except ValidationError:
                return False
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(create, ["Demo", "demo", "DEMO", " demo "])), 1)
        self.assertEqual(len(self.bot.list_strategies()), 1)
