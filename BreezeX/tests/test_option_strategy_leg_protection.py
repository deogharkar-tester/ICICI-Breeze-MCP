from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import StrategyEngine, ValidationError
from checks.check_option_strategy_execution import depth
from checks.check_option_strategy_premium_protection import bind, market
from checks.check_strategy_recovery import fresh_client


class LegProtectionTests(TestCase):
    def setUp(self):
        self.bot, self.client, self.prices, self.poll = self.enterContext(market())
        self.book = self.client._stream.ticks.paper

    def bind(self, **options):
        self.call, self.put = bind(self.bot, self.client, self.prices, **options)

    def enter(self):
        self.bot.start()
        self.assertEqual(self.poll(0, 25000)["execution"]["status"], "FILLED")

    def test_independent_short_exits_and_reentry(self):
        self.bind()
        self.bot.set_leg_protection("trend", "CALL", stoploss=10, exit_scope="LEG")
        self.bot.set_leg_protection("trend", "put", target=25, unit="PERCENT", exit_scope="LEG")
        self.enter()
        levels = self.bot.get_leg_protection("trend")
        self.assertEqual(levels["call"]["stop_premium"], 110)
        self.assertEqual(levels["put"]["target_premium"], 60)
        self.prices[self.call] = 110
        event = self.poll(0, 25000)
        self.assertEqual(event["triggered_legs"], {"call": "LEG_STOPLOSS"})
        self.assertEqual(event["execution"]["gross_pnl"], -650)
        self.assertEqual(event["execution"]["remaining_legs"], ("put",))
        self.assertIsNone(self.bot.get_reentry_status("trend")["last_exit_at"])
        self.assertEqual(list(self.bot.get_auto_execution("trend")["active_legs"]), ["put"])
        self.assertEqual(self.poll(1, 25000)["execution"]["reason"], "POSITION_EXISTS")
        self.prices[self.put] = 60
        event = self.poll(1, 25000)
        self.assertEqual(event["gross_pnl"], 650)
        self.assertEqual(event["execution"]["gross_pnl"], 1300)
        self.assertFalse(self.book.open_costs)
        self.assertIsNotNone(self.bot.get_reentry_status("trend")["last_exit_at"])
        self.assertEqual(self.bot.get_execution_journal("trend")[-1]["triggered_legs"], {"put": "LEG_TARGET"})
        self.prices.update({self.call: 120, self.put: 90})
        self.assertEqual(self.poll(3, 25000)["execution"]["status"], "FILLED")
        self.assertEqual(self.bot.get_leg_protection("trend", "call")["stop_premium"], 130)

    def test_long_default_full_exit(self):
        self.bind(direction="LONG", lots=2)
        self.bot.set_leg_protection("trend", "put", target=10, stoploss=5, unit="percent")
        self.enter()
        levels = self.bot.get_leg_protection("trend", "put")
        self.assertEqual((levels["stop_premium"], levels["target_premium"]), (76, 88))
        self.prices[self.put] = 88
        event = self.poll(0, 25000)
        self.assertEqual(event["reason"], "LEG_TARGET")
        self.assertEqual(len(event["execution"]["legs"]), 2)
        self.assertFalse(self.book.open_costs)

    def test_simultaneous_triggers(self):
        self.bind(direction="LONG")
        self.bot.set_leg_protection("trend", "call", target=10, exit_scope="LEG")
        self.bot.set_leg_protection("trend", "put", stoploss=10, exit_scope="LEG")
        self.enter()
        self.prices.update({self.call: 110, self.put: 70})
        event = self.poll(0, 25000)
        self.assertEqual(event["reason"], "LEG_STOPLOSS")
        self.assertEqual(event["triggered_legs"], {"call": "LEG_TARGET", "put": "LEG_STOPLOSS"})
        self.assertFalse(self.book.open_costs)

    def test_missing_other_quote(self):
        self.bind()
        self.bot.set_leg_protection("trend", "call", stoploss=5, exit_scope="LEG")
        self.enter()
        del self.prices[self.put]
        self.prices[self.call] = 105
        event = self.poll(0, 25000)
        self.assertEqual(event["execution"]["remaining_legs"], ("put",))
        self.assertIsNone(event["gross_pnl"])
        self.assertEqual(self.book.open_costs[self.put, "NFO"][0], -65)

    def test_default_waits_for_missing_quote(self):
        self.bind()
        self.bot.set_leg_protection("trend", "call", stoploss=5)
        self.enter()
        del self.prices[self.put]
        self.prices[self.call] = 105
        self.assertIsNone(self.poll(0, 25000))
        self.assertEqual(self.bot.get_leg_protection("trend", "call")["triggered"], "LEG_STOPLOSS")
        self.prices.update({self.call: 99, self.put: 79})
        self.assertEqual(self.poll(0, 25000)["reason"], "LEG_STOPLOSS")
        self.assertFalse(self.book.open_costs)

    def test_combined_rule_after_partial_exit(self):
        self.bind(lots=2)
        self.bot.set_combined_premium_protection("trend", target=10)
        self.bot.set_leg_protection("trend", "call", stoploss=10, exit_scope="LEG")
        self.enter()
        self.prices[self.call] = 110
        self.poll(0, 25000)
        self.prices.update({self.call: 300, self.put: 60})
        event = self.poll(0, 25000)
        self.assertEqual(event["reason"], "PREMIUM_TARGET")
        self.assertEqual(event["premium_protection"]["current_premium"], 170)
        self.assertEqual(event["gross_pnl"], 1300)

    def test_rupee_stop_overrides_single_leg(self):
        self.bind()
        self.bot.set_auto_protection("trend", stoploss=650)
        self.bot.set_leg_protection("trend", "call", stoploss=10, exit_scope="LEG")
        self.enter()
        self.prices[self.call] = 110
        event = self.poll(0, 25000)
        self.assertEqual(event["reason"], "STOPLOSS")
        self.assertFalse(self.book.open_costs)

    def test_depth_failure_and_recovery(self):
        self.bind(require_depth=True)
        self.bot.set_leg_protection("trend", "put", stoploss=5, exit_scope="LEG")
        with patch.object(self.client._stream.depth, "cached",
                          side_effect=lambda *_: depth(self.prices, self.put, 65)):
            self.enter()
        self.prices[self.put] = 85
        self.assertEqual(self.poll(0, 25000)["execution"]["status"], "BLOCKED")
        self.assertEqual(len(self.book.open_costs), 2)
        path = Path(self.enterContext(TemporaryDirectory())) / "leg.sqlite"
        self.bot.save_state(path)
        fresh = fresh_client(self.client)
        restored = StrategyEngine.restore_state(path, client=fresh)
        self.assertEqual(restored.get_leg_protection("trend", "put")["triggered"], "LEG_STOPLOSS")
        restored.start()
        self.prices[self.put] = 75
        with patch.object(fresh, "get_cached_tick", self.client.get_cached_tick), patch.object(
                fresh._stream.depth, "cached", side_effect=lambda *_: depth(self.prices, self.put, 65)):
            event = restored.run_signal_cycle(fresh, lambda e: e)["trend"]
        self.assertEqual(event["execution"]["remaining_legs"], ("call",))

    def test_config_guards_and_clear(self):
        with self.assertRaises(ValidationError):
            self.bot.set_leg_protection("trend", "call", stoploss=10)
        self.bind()
        for leg, options in (("bad", dict(target=1)), ("call", {}), ("call", dict(stoploss=0)),
                             ("put", dict(target=1, exit_scope="UNKNOWN")), (None, dict(target=1))):
            with self.assertRaises(ValidationError):
                self.bot.set_leg_protection("trend", leg, **options)
        for name in ("put", "call"):
            self.bot.set_leg_protection("trend", name, target=20)
        self.bot.clear_leg_protection("trend", "put")
        self.assertIsNone(self.bot.get_leg_protection("trend", "put"))
        self.bot.clear_leg_protection("trend")
        self.assertEqual(self.bot.get_leg_protection("trend"), {})
        self.enter()
        with self.assertRaises(ValidationError):
            self.bot.clear_leg_protection("trend")
