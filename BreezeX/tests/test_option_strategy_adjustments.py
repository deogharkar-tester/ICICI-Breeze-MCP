from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from breezex import StrategyEngine, ValidationError
from checks.check_option_strategy_adjustments import RULES, bind, expiries, market, quote_preview
from checks.check_strategy_recovery import fresh_client


class AdjustmentTests(TestCase):
    def setUp(self):
        self.bot, self.client, self.prices, self.poll = self.enterContext(market(download=expiries))
        self.call, self.put = bind(self.bot, self.client, self.prices)

    def start(self, **kwargs):
        self.bot.set_adjustment_rules("trend", rules=RULES, **kwargs)
        self.bot.start()
        self.assertEqual(self.poll(0, 25000)["execution"]["status"], "FILLED")

    def test_asymmetric_moves(self):
        self.start()
        self.assertIsNone(self.poll(0, 25039))
        self.assertIsNone(self.poll(0, 24971))
        self.prices["NIFTY"] = 25040
        preview = quote_preview(self.bot, self.prices)
        self.assertEqual(preview["legs"]["put"]["contract"]["strike"], 25050)
        event = self.poll(0, 25040)
        self.assertEqual(event["reason"], "ADJUST_UP")
        self.assertEqual(event["execution"]["legs"]["call"]["symbol"], self.call)
        self.assertEqual(self.bot.get_adjustment_rules("trend")["count"], 1)
        self.assertIsNone(self.poll(0, 25080))

    def test_down_retry(self):
        self.start()
        event = self.poll(0, 24970)
        self.assertEqual(event["execution"]["status"], "BLOCKED")
        self.assertEqual(self.bot.get_adjustment_rules("trend")["count"], 0)
        preview = quote_preview(self.bot, self.prices)
        self.assertEqual(preview["legs"]["call"]["contract"]["strike"], 24950)
        self.assertEqual(self.poll(0, 24970)["execution"]["status"], "FILLED")

    def test_fresh_buy_and_cooldown(self):
        self.bot.set_reentry_rules("trend", cooldown_seconds=90)
        self.bot.set_combined_premium_protection("trend", target=20)
        self.start(reentry_after=["PREMIUM_TARGET"])
        self.prices.update({self.call: 85, self.put: 70})
        self.assertEqual(self.poll(0, 25040)["reason"], "PREMIUM_TARGET")
        self.assertIsNone(self.poll(0, 25040))
        self.assertEqual(self.poll(1, 25040)["execution"]["reason"], "COOLDOWN")
        self.assertEqual(self.poll(2, 25040)["execution"]["status"], "FILLED")
        self.assertEqual(self.bot.get_adjustment_rules("trend")["anchor"], 25040)

    def test_stop_disallowed_and_checkpoint(self):
        self.bot.set_leg_protection("trend", "put", stoploss=10)
        self.start(reentry_after=["LEG_TARGET"])
        self.prices[self.put] = 95
        self.assertEqual(self.poll(0, 25000)["reason"], "LEG_STOPLOSS")
        self.assertEqual(self.poll(1, 25000)["execution"]["reason"], "REENTRY_EXIT_REASON")
        path = Path(self.enterContext(TemporaryDirectory())) / "rules.sqlite"
        self.bot.save_state(path)
        restored = StrategyEngine.restore_state(path, client=fresh_client(self.client))
        state = restored.get_adjustment_rules("trend")
        self.assertEqual(state, self.bot.get_adjustment_rules("trend"))
        self.assertEqual(state["last_exit_reason"], "LEG_STOPLOSS")

    def test_signal_exit_allowed(self):
        self.start(reentry_after=["SIGNAL"])
        self.assertEqual(self.poll(1, 24950)["execution"]["action"], "EXIT")
        self.prices.update({self.call: 92, self.put: 81})
        self.assertEqual(self.poll(2, 25000)["execution"]["status"], "FILLED")

    def test_limits_and_conflicts(self):
        self.bot.set_adjustment_rules("trend", rules=RULES)
        with self.assertRaises(ValidationError):
            self.bot.set_auto_roll("trend", strike_move=50)
        self.bot.clear_adjustment_rules("trend")
        self.assertIsNone(self.bot.get_adjustment_rules("trend"))
        self.bot.set_reentry_rules("trend", max_trades=1)
        self.start()
        self.assertEqual(self.poll(0, 25040)["execution"]["reason"], "MAX_TRADES")
        with self.assertRaises(ValidationError):
            self.bot.clear_adjustment_rules("trend")

    def test_invalid_rules(self):
        for rules in ({}, {"SIDE": {}}, {"UP": {"move": 0, "shifts": {"put": 50}}},
                      {"DOWN": {"move": 10, "shifts": {"unknown": 50}}},
                      {"UP": {"move": 10, "shifts": {"put": 0}}}):
            with self.assertRaises(ValidationError):
                self.bot.set_adjustment_rules("trend", rules=rules)
        with self.assertRaises(ValidationError):
            self.bot.set_adjustment_rules("trend", rules=RULES, reentry_after=["RISK"])
