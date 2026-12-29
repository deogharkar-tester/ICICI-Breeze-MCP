from datetime import timedelta
from unittest import TestCase
from unittest.mock import Mock, patch

from breezex import ValidationError, trading_calendar as cal
from checks.check_strategy_execution import simulation


class ReentryTests(TestCase):
    def setUp(self):
        self.bot, self.client, self.step = self.enterContext(simulation())

    def start(self, **rules):
        self.bot.set_reentry_rules("trend", **rules)
        self.bot.start()

    def state(self):
        return self.bot.get_reentry_status("trend")

    def order(self, minute, price):
        return self.step(minute, price)["execution"]

    def test_cooldown_boundary_and_limit(self):
        self.start(cooldown_seconds=120, max_trades=2)
        self.order(0, 101)
        self.order(1, 99)
        self.assertEqual(self.order(2, 102)["reason"], "COOLDOWN")
        self.assertEqual(self.state()["trades_today"], 1)
        self.assertEqual(self.order(3, 103)["status"], "FILLED")
        self.assertEqual(self.order(4, 98)["status"], "FILLED")
        self.assertEqual(self.order(5, 104)["reason"], "MAX_TRADES")
        self.assertEqual(self.state()["trades_today"], 2)

    def test_no_reentry(self):
        self.start(allow_reentry=False)
        self.order(0, 101)
        self.order(1, 99)
        self.assertEqual(self.order(2, 103)["reason"], "REENTRY_DISABLED")

    def test_daily_rollover_and_carry_cooldown(self):
        self.start(cooldown_seconds=86400, max_trades=1)
        self.order(0, 101)
        self.order(1, 99)
        tomorrow = cal._now() + timedelta(days=1)
        with patch.object(cal, "_now", return_value=tomorrow - timedelta(seconds=1)) as clock:
            self.assertEqual(self.state()["trades_today"], 0)
            self.assertEqual(self.state()["blocked_reason"], "COOLDOWN")
            clock.return_value = tomorrow
            self.assertIsNone(self.state()["blocked_reason"])

    def test_protective_exit_not_blocked(self):
        self.bot.set_auto_protection("trend", target=3)
        self.start(max_trades=1)
        self.order(0, 101)
        self.assertEqual(self.order(0, 104)["action"], "EXIT")
        self.assertEqual(self.order(1, 105)["reason"], "MAX_TRADES")
        self.assertEqual(self.client.get_net_quantity("RELIANCE", mode="PAPER"), 0)

    def test_stoploss_cooldown(self):
        self.bot.set_auto_protection("trend", stoploss=2)
        self.start(cooldown_seconds=90)
        self.order(0, 101)
        self.assertEqual(self.step(1, 98)["reason"], "STOPLOSS")
        self.assertEqual(self.order(2, 102)["reason"], "COOLDOWN")
        self.assertEqual(self.order(3, 103)["status"], "FILLED")

    def test_manual_exit_uses_fill_clock(self):
        self.start(cooldown_seconds=180)
        self.order(0, 101)
        self.client.exit_position("RELIANCE", price=102, paper_price=102)
        filled = cal._now()
        self.assertIsNone(self.step(1, 103))
        self.assertEqual(self.state()["last_exit_at"], filled)
        self.assertIsNone(self.step(1, 103))
        self.assertEqual(self.order(2, 104)["reason"], "COOLDOWN")
        self.assertEqual(self.order(3, 105)["status"], "FILLED")

    def test_failed_fills_do_not_consume_limit(self):
        self.start(max_trades=1)
        with patch.object(self.client, "_entry_guard", side_effect=ValidationError("Blocked")):
            self.assertEqual(self.order(0, 101)["status"], "BLOCKED")
        self.assertEqual(self.state()["trades_today"], 0)
        self.assertEqual(self.order(1, 102)["status"], "FILLED")
        self.assertEqual(self.order(2, 103)["reason"], "POSITION_EXISTS")
        self.assertEqual(self.state()["trades_today"], 1)

    def test_client_guard_still_applies(self):
        self.client.set_trade_limits(1, mode="PAPER")
        self.start(max_trades=3)
        self.order(0, 101)
        self.assertEqual(self.order(1, 99)["status"], "FILLED")
        self.assertEqual(self.order(2, 103)["status"], "BLOCKED")
        self.assertEqual(self.state()["trades_today"], 1)

    def test_confirmation_retry(self):
        self.bot.set_signal_confirmation("trend", observations=1)
        self.start(cooldown_seconds=120)
        self.order(0, 101)
        self.order(1, 99)
        self.assertEqual(self.order(2, 102)["reason"], "COOLDOWN")
        self.assertIsNone(self.step(2, 102))
        self.assertEqual(self.order(3, 103)["status"], "FILLED")

    def test_lifecycle_and_reconfiguration_preserve_fills(self):
        self.start(max_trades=1)
        self.order(0, 101)
        self.order(1, 99)
        self.bot.stop()
        self.bot.clear_auto_execution("trend")
        self.bot.set_auto_execution("trend", self.client, quantity=2)
        self.bot.clear_reentry_rules("trend")
        self.assertEqual(self.state()["trades_today"], 1)
        self.assertIsNone(self.state()["blocked_reason"])
        self.start(max_trades=1)
        self.assertEqual(self.order(2, 104)["reason"], "MAX_TRADES")

    def test_callback_exception_and_strategy_isolation(self):
        self.bot.create_strategy("other", "NIFTYETF")
        self.start(max_trades=1)
        with self.assertRaises(RuntimeError):
            self.step(0, 101, Mock(side_effect=RuntimeError))
        self.assertEqual(self.state()["trades_today"], 1)
        self.assertEqual(self.bot.get_reentry_status("other")["trades_today"], 0)

    def test_invalid_rules_are_atomic(self):
        before = self.bot.set_reentry_rules("trend", max_trades=2)
        for options in (dict(allow_reentry=1), dict(max_trades=False), dict(max_trades=0),
                        dict(max_trades=1.5), dict(cooldown_seconds=True), dict(cooldown_seconds=-1),
                        dict(cooldown_seconds=0.1), dict(cooldown_seconds=86401)):
            with self.assertRaises(ValidationError):
                self.bot.set_reentry_rules("trend", **options)
        self.assertEqual(before, self.state())
        self.bot.start()
        with self.assertRaises(ValidationError):
            self.bot.clear_reentry_rules("trend")
