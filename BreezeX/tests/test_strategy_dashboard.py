from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import StrategyEngine, ValidationError
from checks.check_strategy_execution import simulation
from checks.check_strategy_reconciliation import broker, reconnect


class DashboardTests(TestCase):
    def setUp(self):
        self.bot = StrategyEngine()
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def test_empty_and_detached(self):
        self.assertEqual(self.bot.get_strategy_dashboard()["summary"]["strategies"], 0)
        with self.assertRaises(ValidationError):
            self.bot.get_strategy_runtime("unknown")
        self.bot.create_strategy("Index", "NIFTY", exchange="INDEX")
        self.bot.get_strategy_dashboard()["strategies"]["Index"]["errors"] = 5
        self.assertEqual(self.bot.get_strategy_runtime("index")["errors"], 0)

    def test_active_and_latency(self):
        self.bot.create_strategy("Index", "NIFTY", exchange="INDEX")
        self.bot.start()
        with patch("breezex.automation_monitor.perf_counter", side_effect=[1, 1.25, 1.5]):
            dashboard = self.bot.run_once(lambda _: self.bot.get_strategy_dashboard())["Index"]
        self.assertEqual(dashboard["summary"]["busy"], 1)
        self.assertEqual(dashboard["strategies"]["Index"]["active_ms"], 250)
        stats = self.bot.get_strategy_runtime("Index")
        self.assertEqual((stats["last_ms"], stats["average_ms"], stats["max_ms"]), (500, 500, 500))
        self.assertFalse(stats["busy"])

    def test_filled_before_callback_failure(self):
        with simulation() as (bot, _, step):
            bot.start()
            def fail(event):
                raise RuntimeError("private detail")
            with self.assertRaises(RuntimeError):
                step(0, 101, fail)
            step(0, 101)
            step(1, 99)
            dashboard = bot.get_strategy_dashboard()
            row = dashboard["strategies"]["trend"]
            self.assertEqual((row["polls"], row["dispatched"], row["skipped"], row["errors"]), (3, 1, 1, 1))
            self.assertEqual((row["fills"], row["position"], row["last_signal"]), (2, "FLAT", "SELL"))
            self.assertNotIn("private detail", str(dashboard))

    def test_live_partial_and_recovery(self):
        with broker() as (bot, client, step, state):
            path = self.root / "state.sqlite"
            bot.save_state(path)
            bot.start()
            step(0, 101)
            self.assertEqual(bot.get_strategy_dashboard()["strategies"]["trend"]["position"], "PENDING")
            state.fill("1", 1)
            reconnect(client)
            step(1, 101)
            with patch("breezex.api.call", side_effect=AssertionError):
                row = bot.get_strategy_dashboard()["strategies"]["trend"]
                self.assertEqual((row["fills"], row["submitted"], row["reconciliation"]), (1, 1, "MATCHED"))
                restored = StrategyEngine.restore_state(path)
                summary = restored.get_strategy_dashboard()["summary"]
                self.assertEqual((summary["recovery"], summary["fills"]), (1, 0))

    def test_parallel_and_alerts(self):
        with simulation() as (bot, client, step):
            token = bot.subscribe_strategy_alerts(lambda row: None)
            try:
                bot.start()
                step(0, 101)
                bot.run_multi_strategy_cycle(client, lambda row: None)
                data = bot.get_strategy_dashboard()
                self.assertEqual(data["alerts"]["subscriptions"], 1)
                self.assertEqual(data["strategies"]["trend"]["skipped"], 1)
            finally:
                bot.unsubscribe_strategy_alerts(token)

    def test_unregister_resets(self):
        self.bot.create_strategy("Index", "NIFTY", exchange="INDEX")
        self.bot.start()
        self.bot.run_once(lambda _: None)
        self.bot.stop()
        self.bot.unregister_strategy("Index")
        self.bot.create_strategy("Index", "NIFTY", exchange="INDEX")
        self.assertEqual(self.bot.get_strategy_runtime("Index")["polls"], 0)

    def test_html(self):
        self.bot.create_strategy("<script>alert(1)</script>", "NIFTY", exchange="INDEX")
        path = self.bot.export_strategy_dashboard(self.root / "report.html")
        html = path.read_text()
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script>", html)
        self.assertIn("Last completion", html)
        with self.assertRaises(FileExistsError):
            self.bot.export_strategy_dashboard(path)
