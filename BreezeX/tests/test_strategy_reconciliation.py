from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import StrategyEngine, ValidationError
from breezex.exceptions import NetworkError
from checks.check_strategy_reconciliation import broker, reconnect


class ReconciliationTests(TestCase):
    def setUp(self):
        self.bot, self.client, self.step, self.state = self.enterContext(broker())
        self.bot.start()

    def status(self):
        return self.bot.get_reconciliation_status("trend")["status"]

    def test_missed_partial_entry_and_exit(self):
        self.step(0, 101)
        self.state.fill("1", 1)
        reconnect(self.client)
        self.assertEqual(self.step(1, 101)["execution"]["filled_quantity"], 1)
        self.assertEqual(self.status(), "MATCHED")
        self.assertEqual(self.step(2, 99)["execution"]["action"], "EXIT")
        self.state.fill("2")
        reconnect(self.client)
        self.assertEqual(self.step(3, 99)["trigger"], "ORDER_UPDATE")
        self.assertEqual(self.bot.get_auto_execution("trend")["held_quantity"], 0)
        self.assertIsNone(self.step(3, 99))
        self.assertEqual(len(self.state.calls), 2)

    def test_deliberate_disconnect(self):
        self.client.ws_disconnect()
        self.assertIsNone(self.step(0, 101))
        self.assertEqual(self.status(), "DISCONNECTED")
        self.assertFalse(self.state.calls)

    def test_external_position_requires_manual_check(self):
        self.state.net = 1
        reconnect(self.client)
        self.assertIsNone(self.step(0, 101))
        self.assertEqual(self.status(), "CONFLICT")
        self.state.net = 0
        self.assertIsNone(self.step(1, 101))
        self.assertEqual(self.bot.reconcile_strategy("trend")["status"], "MATCHED")
        self.assertEqual(self.step(2, 101)["execution"]["status"], "SUBMITTED")

    def test_external_order(self):
        self.state.orders.append(dict(stock_code="RELIND", status="OPEN"))
        reconnect(self.client)
        self.assertIsNone(self.step(0, 101))
        self.assertEqual(self.status(), "CONFLICT")

    def test_foreign_activity_same_net(self):
        self.step(0, 101)
        self.state.fill("1")
        self.step(1, 101)
        self.state.trades.append(dict(self.state.trades[0], order_id="9"))
        reconnect(self.client)
        self.assertIsNone(self.step(2, 99))
        self.assertEqual(self.status(), "CONFLICT")

    def test_drop_during_broker_read(self):
        def drop(*args, **kwargs):
            self.client._stream.socket.connected = False
            return 0

        with patch.object(self.client, "get_net_quantity", side_effect=drop):
            self.assertEqual(self.bot.reconcile_strategy("trend")["status"], "DISCONNECTED")
        self.assertFalse(self.state.calls)

    def test_pending(self):
        self.step(0, 101)
        reconnect(self.client)
        self.assertIsNone(self.step(1, 101))
        self.assertEqual(self.status(), "PENDING")
        self.state.fill("1")
        with patch("breezex.automation.monotonic", return_value=1e12):
            self.assertEqual(self.step(2, 101)["trigger"], "ORDER_UPDATE")
        self.assertEqual(len(self.state.calls), 1)

    def test_unavailable(self):
        reconnect(self.client)
        with patch.object(self.client, "get_net_quantity", side_effect=NetworkError):
            self.assertIsNone(self.step(0, 101))
        self.assertEqual(self.status(), "UNAVAILABLE")
        with patch("breezex.automation.monotonic", return_value=1e12):
            self.assertIsNone(self.step(1, 101))
        self.assertEqual(self.status(), "MATCHED")
        self.assertFalse(self.state.calls)

    def test_restored_stays_disarmed(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "bot.sqlite"
        self.bot.save_state(path)
        self.step(0, 101)
        self.state.fill("1")
        restored = StrategyEngine.restore_state(path)
        self.client.set_trading_mode("PAPER")
        result = restored.reconcile_strategy("trend", client=self.client)
        self.assertEqual(result["status"], "MATCHED")
        self.assertTrue(result["recovered"])
        self.assertIsNone(restored.get_auto_execution("trend"))
        with self.assertRaises(ValidationError):
            restored.start()
