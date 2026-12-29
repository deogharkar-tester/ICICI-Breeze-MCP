"""Cross-feature acceptance checks using simulated markets and broker responses."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from breezex import StrategyEngine, ValidationError
from checks.check_strategy_execution import simulation
from checks.check_strategy_reconciliation import broker, reconnect
from checks.check_strategy_recovery import fresh_client


class AutomationAcceptanceTests(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "state.sqlite"

    def test_risk_alerts_journal_and_dashboard_agree(self):
        with simulation() as (bot, client, step):
            bot.set_strategy_risk("trend", max_loss=10, exit_on_breach=True)
            alerts = []
            token = bot.subscribe_strategy_alerts(alerts.append, events="EXECUTION")
            self.addCleanup(bot.unsubscribe_strategy_alerts, token)
            bot.start()
            for minute, price in enumerate((105, 100, 106)):
                step(minute, price)
            self.assertTrue(bot.flush_strategy_alerts(token))
            self.assertEqual(alerts, bot.get_execution_journal("trend"))
            self.assertEqual([r["status"] for r in alerts], ["FILLED", "FILLED", "BLOCKED"])
            self.assertEqual(alerts[1]["trigger"], "RISK")
            self.assertEqual(client.get_net_quantity("RELIANCE", mode="PAPER"), 0)
            row = bot.get_strategy_dashboard()["strategies"]["trend"]
            self.assertEqual((row["risk_breach"], row["fills"], row["blocked"]), ("MAX_LOSS", 2, 1))

    def test_callback_failure_checkpoint_preserves_fill_and_claim(self):
        with simulation() as (bot, client, step):
            bot.save_state(self.path)
            bot.start()
            def fail(event):
                raise RuntimeError("callback failed after entry")
            with self.assertRaises(RuntimeError):
                step(0, 101, fail)
            other = fresh_client(client)
            restored = StrategyEngine.restore_state(self.path, client=other)
            self.assertEqual(restored.get_strategy_logs()[-1]["event"], "ERROR")
            self.assertEqual(restored.get_strategy_runtime("trend")["polls"], 0)
            restored.start()
            other.get_live_freshness = client.get_live_freshness
            other.get_live_candles = client.get_live_candles
            other.get_cached_tick = client.get_cached_tick
            self.assertEqual(restored.run_signal_cycle(other, lambda e: e), {})
            self.assertEqual(other.get_net_quantity("RELIANCE", mode="PAPER"), 2)
            self.assertEqual(len(restored.get_execution_journal()), 1)

    def test_reconnect_partial_fill_conflict_and_restart(self):
        with broker() as (bot, client, step, state):
            bot.save_state(self.path)
            bot.start()
            step(0, 101)
            state.fill("1", 1)
            reconnect(client)
            self.assertEqual(step(1, 101)["trigger"], "ORDER_UPDATE")
            state.net = 3
            reconnect(client)
            self.assertIsNone(step(2, 99))
            row = bot.get_strategy_dashboard()["strategies"]["trend"]
            self.assertEqual((row["fills"], row["reconciliation"]), (1, "CONFLICT"))
            restored = StrategyEngine.restore_state(self.path)
            self.assertEqual(restored.reconcile_strategy("trend", client=client)["status"], "CONFLICT")
            with self.assertRaises(ValidationError):
                restored.start()
            self.assertEqual(len(state.calls), 1)

    def test_parallel_cycle_does_not_repeat_serial_claim(self):
        with simulation() as (bot, client, step):
            bot.start()
            step(0, 101)
            result = bot.run_multi_strategy_cycle(client, lambda e: e)
            self.assertEqual(result["trend"]["status"], "SKIPPED")
            self.assertEqual(step(1, 99)["execution"]["action"], "EXIT")
            stats = bot.get_strategy_runtime("trend")
            self.assertEqual((stats["polls"], stats["skipped"], stats["fills"]), (3, 1, 2))
            self.assertEqual(client.get_net_quantity("RELIANCE", mode="PAPER"), 0)
