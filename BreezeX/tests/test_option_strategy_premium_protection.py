from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import OptionStrategyEngine, StrategyEngine, ValidationError
from checks.check_option_strategy_execution import depth
from checks.check_option_strategy_premium_protection import bind, market
from checks.check_strategy_recovery import fresh_client


class PremiumProtectionTests(TestCase):
    def setUp(self):
        self.bot, self.client, self.prices, self.poll = self.enterContext(market())

    def start(self, **settings):
        self.bot.set_combined_premium_protection("trend", **settings)
        self.bot.start()
        return self.poll(0, 25000)["execution"]

    def state(self):
        return self.bot.get_combined_premium_protection("trend")

    def test_long_and_short_boundaries(self):
        for direction, stop, target in (("LONG", 160, 210), ("SHORT", 200, 150)):
            for price, reason in ((stop, "PREMIUM_STOPLOSS"), (target, "PREMIUM_TARGET")):
                with market() as (bot, client, prices, poll):
                    call, _ = bind(bot, client, prices, direction, lots=2)
                    bot.set_combined_premium_protection("trend", stoploss=20, target=30)
                    bot.start()
                    poll(0, 25000)
                    state = bot.get_combined_premium_protection("trend")
                    self.assertEqual((state["entry_premium"], state["stop_premium"], state["target_premium"]),
                                     (180, stop, target))
                    prices[call] = price - 80
                    event = poll(0, 25000)
                    self.assertEqual(event["reason"], reason)
                    self.assertEqual(event["gross_pnl"], (-20 if price == stop else 30)*130)
                    self.assertFalse(client._stream.ticks.paper.open_costs)
                    self.assertIsNone(bot.get_combined_premium_protection("trend")["entry_premium"])
                    self.assertEqual(bot.get_execution_journal("trend")[-1]["premium_protection"]["triggered"], reason)

    def test_percentage_and_reentry(self):
        call, put = bind(self.bot, self.client, self.prices)
        self.start(stoploss=10, target=25, unit="percent")
        self.assertEqual((self.state()["stop_premium"], self.state()["target_premium"]), (198, 135))
        self.prices[call] = 118
        self.assertEqual(self.poll(0, 25000)["reason"], "PREMIUM_STOPLOSS")
        self.prices.update({call: 121, put: 79})
        self.poll(2, 25000)
        self.assertEqual((self.state()["stop_premium"], self.state()["target_premium"]), (220, 150))

    def ratio(self, buy_price):
        plan = OptionStrategyEngine().ratio_spread("NIFTY", strikes=[25000, 25050], lots=3)
        self.bot.set_multileg_execution("trend", self.client, **plan.to_automation_kwargs())
        buy, sell = [r["symbol"] for r in plan.resolve_legs(self.client).values()]
        self.prices.update({buy: buy_price, sell: 40})
        return buy, sell

    def test_signed_ratio_and_scaling(self):
        buy, sell = self.ratio(100)
        self.start(stoploss=10, target=5)
        self.assertEqual(self.state()["entry_premium"], 20)
        self.prices.update({buy: 120, sell: 50})
        self.assertIsNone(self.poll(0, 25000))
        self.prices[buy] = 125
        result = self.poll(0, 25000)
        self.assertEqual(result["gross_pnl"], 975)
        self.assertEqual(result["reason"], "PREMIUM_TARGET")

    def test_zero_premium_percent_rejected_before_fill(self):
        self.ratio(80)
        self.assertEqual(self.start(stoploss=10, unit="PERCENT")["status"], "BLOCKED")
        self.assertFalse(self.client._stream.ticks.paper.orders)
        self.assertIsNone(self.state()["entry_premium"])

    def test_unavailable_leg_never_triggers(self):
        call, put = bind(self.bot, self.client, self.prices)
        self.start(stoploss=10)
        self.prices[call] = 150
        del self.prices[put]
        self.assertIsNone(self.poll(0, 25000))
        self.assertIsNone(self.state()["triggered"])
        self.assertEqual(len(self.client._stream.ticks.paper.open_costs), 2)

    def test_exit_retry_and_checkpoint(self):
        call, put = bind(self.bot, self.client, self.prices, require_depth=True)
        cache = self.client._stream.depth
        with patch.object(cache, "cached", side_effect=lambda *_: depth(self.prices, put, 65)):
            self.start(stoploss=10)
        self.prices.update({call: 121, put: 79})
        event = self.poll(0, 25000)
        self.assertEqual(event["execution"]["status"], "BLOCKED")
        self.assertEqual(self.state()["triggered"], "PREMIUM_STOPLOSS")
        path = Path(self.enterContext(TemporaryDirectory())) / "monitor.sqlite"
        self.bot.save_state(path)
        fresh = fresh_client(self.client)
        recovered = StrategyEngine.restore_state(path, client=fresh)
        self.assertEqual(recovered.get_combined_premium_protection("trend"), self.state())
        self.prices[call] = 95
        recovered.start()
        with patch.object(fresh, "get_cached_tick", self.client.get_cached_tick), patch.object(
                fresh._stream.depth, "cached", side_effect=lambda *_: depth(self.prices, put, 65)):
            retry = recovered.run_signal_cycle(fresh, lambda event: event)["trend"]
        self.assertEqual(retry["reason"], "PREMIUM_STOPLOSS")
        self.assertEqual(retry["execution"]["status"], "FILLED")
        self.assertFalse(fresh._stream.ticks.paper.open_costs)

    def test_rupee_limit_still_works(self):
        call, put = bind(self.bot, self.client, self.prices)
        self.bot.set_auto_protection("trend", stoploss=65)
        self.start(target=20)
        self.prices[call] = 101
        self.assertEqual(self.poll(0, 25000)["reason"], "STOPLOSS")
        self.assertIsNone(self.state()["entry_premium"])

    def test_configuration_guards(self):
        with self.assertRaises(ValidationError):
            self.bot.set_combined_premium_protection("trend", target=5)
        bind(self.bot, self.client, self.prices)
        for settings in ({}, dict(stoploss=0), dict(target=-1), dict(target=True), dict(target=5, unit="INR")):
            with self.assertRaises(ValidationError):
                self.bot.set_combined_premium_protection("trend", **settings)
        self.bot.set_combined_premium_protection("trend", target=5)
        self.bot.clear_combined_premium_protection("trend")
        self.assertIsNone(self.state())
        self.start(stoploss=10)
        with self.assertRaises(ValidationError):
            self.bot.clear_combined_premium_protection("trend")
