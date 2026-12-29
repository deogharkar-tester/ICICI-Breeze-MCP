from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch

from breezex import ValidationError
from checks.check_strategy_execution import simulation


class StrategySizingTests(TestCase):
    def setUp(self):
        self.bot, self.client, self.step = self.enterContext(simulation())
        self.bot.clear_auto_execution("trend")
        self.client.allocate_capital("Trend", 50000, total_capital=100000, mode="PAPER")

    def bind(self, **options):
        return self.bot.set_auto_execution("trend", self.client, **options)

    def preview(self, price=101):
        return self.bot.preview_auto_quantity("trend", entry_price=price)

    def quantity(self):
        return self.bot.get_auto_execution("trend")["quantity"]

    def test_resized_after_exit(self):
        self.bind(allocation_percent=50, risk_percent=1)
        self.bot.set_auto_protection("trend", stoploss=5)
        self.bot.start()
        entry = self.step(0, 101)["execution"]
        self.assertEqual(entry["sizing"]["planned_risk"], 250)
        self.assertEqual(self.quantity(), 50)
        self.client.allocate_capital("trend", 25000)
        self.assertEqual(self.step(1, 96)["execution"]["quantity"], 50)
        self.assertIsNone(self.quantity())
        self.assertEqual(self.step(2, 102)["execution"]["quantity"], 25)

    def test_capital_only(self):
        self.bind(allocation_percent=10)
        self.assertEqual(self.preview()["quantity"], 49)
        self.assertIsNone(self.quantity())
        self.bot.start()
        self.assertEqual(self.step(0, 101)["execution"]["quantity"], 49)
        self.client.allocate_capital("trend", 0)
        self.assertEqual(self.step(1, 99)["execution"]["quantity"], 49)
        self.assertIsNone(self.quantity())
        self.assertEqual(self.step(2, 103)["execution"]["status"], "BLOCKED")

    def test_cost_and_tighter_trail(self):
        self.bind(risk_percent=1, cost_per_unit="0.50")
        self.bot.set_auto_protection("trend", stoploss=5, trail_amount=2)
        plan = self.preview()
        self.assertEqual(plan["quantity"], 200)
        self.assertEqual(plan["planned_cost"], 20300)
        self.assertEqual(plan["planned_risk"], 500)

    def test_cost_does_not_exceed_budget(self):
        self.bind(allocation_percent="0.201", cost_per_unit="0.51")
        self.assertEqual(self.preview(100)["allocated_capital"], Decimal("100.50"))
        self.assertEqual(self.preview(100)["quantity"], 0)

    def test_notional_cap(self):
        self.bind(risk_percent=100)
        self.bot.set_auto_protection("trend", stoploss=1)
        self.assertEqual(self.preview(200)["quantity"], 250)

    def test_derivative_lot_and_cap(self):
        self.bot.update_strategy("trend", symbol="NIFTY 29 DEC 2026 25000 CALL", exchange="NFO")
        self.bind(risk_percent=2, max_quantity=150)
        self.bot.set_auto_protection("trend", stoploss=5)
        plan = self.preview(100)
        self.assertEqual((plan["lot_size"], plan["lots"], plan["quantity"]), (65, 2, 130))
        self.client.allocate_capital("trend", 6000)
        self.assertEqual(self.preview(100)["quantity"], 0)

    def test_must_have_stop(self):
        self.bind(risk_percent=1)
        self.bot.set_auto_protection("trend", target=5)
        with self.assertRaises(ValidationError):
            self.preview()
        self.bot.start()
        self.assertEqual(self.step(0, 101)["execution"]["status"], "BLOCKED")
        self.assertIsNone(self.quantity())

    def test_no_affordable_unit(self):
        self.bind(allocation_percent=0.1)
        self.bot.start()
        with patch.object(self.client, "place_order") as place:
            self.assertEqual(self.step(0, 101)["execution"]["reason"], "INSUFFICIENT_BUDGET")
            place.assert_not_called()

    def test_reservation_isolation(self):
        self.client.allocate_capital("other", 50000)
        with self.assertRaises(ValidationError):
            self.client.allocate_capital("trend", 50001)
        self.bind(allocation_percent=100)
        self.assertEqual(self.preview(100)["quantity"], 500)
        self.assertEqual(self.client.get_available_capital(), 0)
        self.bot.clear_auto_execution("trend")
        self.assertEqual(self.client.get_used_capital("trend"), 50000)

    def test_rejection_does_not_record_quantity(self):
        self.bind(allocation_percent=50)
        self.bot.start()
        with patch.object(self.client, "_entry_guard", side_effect=ValidationError("Blocked")):
            self.assertEqual(self.step(0, 101)["execution"]["status"], "BLOCKED")
        self.assertIsNone(self.quantity())

    def test_invalid_options(self):
        for options in (dict(quantity=2, risk_percent=1), dict(allocation_percent=True),
                        dict(allocation_percent=101), dict(risk_percent=0), dict(risk_percent="nan"),
                        dict(risk_percent=1, max_quantity=False), dict(allocation_percent=5, cost_per_unit=-1),
                        dict(quantity=2, max_quantity=3), dict(max_quantity=10)):
            with self.subTest(options=options), self.assertRaises(ValidationError):
                self.bind(**options)
        self.assertIsNone(self.bot.get_auto_execution("trend"))

    def test_quote_expires_while_sizing(self):
        self.bind(allocation_percent=50)
        self.bot.start()
        original = self.client._capital_snapshot
        def expire(mode):
            self.client.get_cached_tick.return_value = None
            return original(mode)
        with patch.object(self.client, "_capital_snapshot", side_effect=expire):
            self.assertEqual(self.step(0, 101)["execution"]["reason"], "STALE_QUOTE")
        self.assertIsNone(self.quantity())

    def test_fixed_and_live_preview_guards(self):
        self.bind(quantity=2)
        with self.assertRaises(ValidationError):
            self.preview()
        self.bot.clear_auto_execution("trend")
        self.bind(allocation_percent=50)
        self.client.set_trading_mode("LIVE", confirm_live=True)
        with self.assertRaises(ValidationError):
            self.preview()
