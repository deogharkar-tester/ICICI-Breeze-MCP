import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from breezex import StrategyEngine, ValidationError, configure_logging, disable_logging
from checks.check_strategy_execution import simulation
from checks.check_strategy_fno import market
from checks.check_strategy_reconciliation import broker, reconnect
from checks.check_strategy_recovery import fresh_client


class JournalTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def test_lifecycle_and_bound(self):
        bot = StrategyEngine()
        bot.create_strategy("Trend", "NIFTY", exchange="INDEX")
        for _ in range(501):
            bot.start()
            bot.stop()
        logs = bot.get_strategy_logs("trend")
        self.assertEqual(len(logs), 1000)
        self.assertEqual(logs[-1]["sequence"], 1003)
        self.assertEqual(bot.get_strategy_logs(status="running", limit=1), logs[-2:-1])
        for invalid in (0, True, -1, "1"):
            with self.assertRaises(ValidationError):
                bot.get_strategy_logs(limit=invalid)

    def test_callback_failure_and_logging(self):
        def fail(event):
            event["execution"]["status"] = "tampered"
            raise RuntimeError("secret payload")

        with simulation() as (bot, _, step):
            configure_logging(log_dir=self.root)
            self.addCleanup(disable_logging)
            bot.start()
            with self.assertRaises(RuntimeError):
                step(0, 101, fail)
            self.assertIsNone(step(0, 101))
            self.assertEqual([r["status"] for r in bot.get_execution_journal()], ["FILLED"])
            self.assertEqual(bot.get_strategy_logs(event="error")[0]["error_type"], "RuntimeError")
            text = (self.root / "breezex.log").read_text()
            self.assertIn("event=EXECUTION", text)
            self.assertNotIn("secret payload", text + str(bot.get_strategy_logs()))

    def test_protection_export(self):
        with simulation() as (bot, _, step):
            bot.set_auto_protection("trend", stoploss=5)
            bot.start()
            step(0, 101)
            step(1, 102)
            step(2, 95)
            path = self.root / "journal.jsonl"
            self.assertEqual(bot.export_execution_journal(path, "TREND", status="filled"), 2)
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual(rows[1]["trigger"], "PROTECTION")
            self.assertEqual(rows[0]["fill_price"], "101")
            with self.assertRaises(FileExistsError):
                bot.export_execution_journal(path)

    def test_suppressed(self):
        with simulation() as (bot, _, step):
            bot.set_signal_confirmation("trend")
            bot.start()
            self.assertIsNone(step(0, 101))
            self.assertEqual(bot.get_strategy_logs()[-1]["status"], "SUPPRESSED")
            self.assertFalse(bot.get_execution_journal())

    def test_checkpoint(self):
        with simulation() as (bot, client, step):
            path = self.root / "bot.sqlite"
            bot.save_state(path)
            bot.start()
            step(0, 101)
            recovered = StrategyEngine.restore_state(path, client=fresh_client(client))
            self.assertEqual(recovered.get_strategy_logs(), bot.get_strategy_logs())
            recovered.start()
            self.assertEqual(recovered.get_strategy_logs()[-1]["sequence"], len(bot.get_strategy_logs()) + 1)

    def test_reconnect(self):
        with broker() as (bot, client, step, state):
            bot.start()
            step(0, 101)
            step(1, 101)
            step(2, 101)
            state.fill("1")
            reconnect(client)
            step(3, 101)
            rows = bot.get_execution_journal()
            self.assertEqual([r["status"] for r in rows], ["SUBMITTED", "OPEN", "FILLED"])
            self.assertTrue(all(r["mode"] == "LIVE" and r["order_id"] == "1" for r in rows))
            self.assertEqual(bot.get_strategy_logs(event="reconciliation")[-1]["status"], "MATCHED")

    def test_basket_snapshot(self):
        with market() as (bot, client, prices, poll):
            bot.set_multileg_execution("trend", client, legs={
                "lower": dict(instrument="CE", strike="ATM", direction="LONG"),
                "upper": dict(instrument="CE", strike="OTM", direction="SHORT")})
            legs = bot.preview_multileg_contracts("trend", spot_price=25000)
            prices.update({p["contract"]["symbol"]: 100 for p in legs.values()})
            bot.start()
            poll(0, 25000)["execution"]["legs"].clear()
            bot.get_execution_journal()[0]["legs"].clear()
            self.assertEqual(set(bot.get_execution_journal()[0]["legs"]), set(legs))
