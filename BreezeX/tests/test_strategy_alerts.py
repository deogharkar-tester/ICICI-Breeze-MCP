from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from breezex import StrategyEngine, ValidationError
from checks.check_strategy_execution import simulation
from checks.check_strategy_reconciliation import broker, reconnect


class StrategyAlertTests(TestCase):
    def setUp(self):
        self.bot = StrategyEngine()
        self.bot.create_strategy("Trend", "NIFTY", exchange="INDEX")

    def subscribe(self, bot, callback, **kwargs):
        token = bot.subscribe_strategy_alerts(callback, **kwargs)
        self.addCleanup(bot.unsubscribe_strategy_alerts, token)
        return token

    def test_filters_and_no_replay(self):
        with simulation() as (bot, _, step):
            bot.set_auto_protection("trend", stoploss=5)
            rows = []
            token = self.subscribe(bot, rows.append, name="TREND", events=["execution", "signal"],
                                   statuses="filled", mode="paper", triggers="protection")
            bot.start()
            step(0, 101)
            step(1, 95)
            step(1, 95)
            self.assertTrue(bot.flush_strategy_alerts(token))
            self.assertEqual([r["action"] for r in rows], ["EXIT"])
            self.assertEqual(rows[0]["trigger"], "PROTECTION")

    def test_isolated_overflow(self):
        started, release = Event(), Event()
        slow, fast = [], []

        def block(row):
            slow.append(row["status"])
            started.set()
            release.wait(5)

        a = self.subscribe(self.bot, block, queue_size=1)
        b = self.subscribe(self.bot, fast.append)
        try:
            self.bot.start()
            self.assertTrue(started.wait(2))
            self.bot.pause()
            self.bot.resume()
            self.bot.stop()
            self.assertTrue(self.bot.flush_strategy_alerts(b))
            self.assertEqual(len(fast), 4)
            self.assertFalse(self.bot.flush_strategy_alerts(a, timeout=0))
            self.assertEqual(self.bot.get_strategy_alert_status(a)["dropped"], 2)
        finally:
            release.set()
        self.assertTrue(self.bot.flush_strategy_alerts(a))
        self.assertEqual(slow, ["RUNNING", "STOPPED"])

    def test_failure_and_mutation(self):
        rows = []

        def notify(row):
            rows.append(row["status"])
            row.clear()
            if len(rows) == 1:
                raise RuntimeError("private exception")

        token = self.subscribe(self.bot, notify)
        self.bot.start()
        self.bot.stop()
        self.assertTrue(self.bot.flush_strategy_alerts(token))
        stats = self.bot.get_strategy_alert_status(token)
        self.assertEqual((stats["callback_errors"], stats["delivered"]), (1, 1))
        self.assertEqual(rows, ["RUNNING", "STOPPED"])
        self.assertEqual(self.bot.get_strategy_logs()[-1]["status"], "STOPPED")
        self.assertNotIn("private exception", str(stats))

    def test_live_reconnect(self):
        with broker() as (bot, client, step, state):
            rows = []
            token = self.subscribe(bot, rows.append, mode="LIVE", events=["RECONCILIATION", "EXECUTION"])
            bot.start()
            step(0, 101)
            state.fill("1")
            reconnect(client)
            step(1, 101)
            self.assertTrue(bot.flush_strategy_alerts(token))
            self.assertEqual([r["status"] for r in rows], ["SUBMITTED", "MATCHED", "FILLED"])
            self.assertEqual(len(state.calls), 1)

    def test_callback_can_unsubscribe(self):
        done = Event()

        def once(row):
            self.bot.unsubscribe_strategy_alerts(token)
            done.set()

        token = self.bot.subscribe_strategy_alerts(once)
        self.bot.start()
        self.assertTrue(done.wait(2))
        self.bot.stop()
        with self.assertRaises(ValidationError):
            self.bot.get_strategy_alert_status(token)

    def test_checkpoint_excludes_handlers(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "state.sqlite"
        rows = []
        token = self.subscribe(self.bot, rows.append)
        self.bot.save_state(path)
        restored = StrategyEngine.restore_state(path)
        with self.assertRaises(ValidationError):
            restored.get_strategy_alert_status(token)
        restored.start()
        self.assertFalse(rows)

    def test_invalid_settings(self):
        for options in (dict(events="INVALID"), dict(queue_size=True), dict(queue_size=0),
                        dict(mode="test"), dict(name=""), dict(statuses=[])):
            with self.assertRaises(ValidationError):
                self.bot.subscribe_strategy_alerts(print, **options)
        with self.assertRaises(ValidationError):
            self.bot.subscribe_strategy_alerts(None)
        token = self.subscribe(self.bot, print)
        with self.assertRaises(ValidationError):
            self.bot.flush_strategy_alerts(token, timeout=float("nan"))

    def test_worker_start_failure(self):
        rows = []
        token = self.subscribe(self.bot, rows.append)
        with patch("breezex.automation_alerts.Thread.start", side_effect=RuntimeError):
            self.bot.start()
        self.bot.stop()
        self.assertTrue(self.bot.flush_strategy_alerts(token))
        self.assertEqual(self.bot.get_strategy_alert_status(token)["dropped"], 1)
        self.assertEqual([r["status"] for r in rows], ["STOPPED"])
