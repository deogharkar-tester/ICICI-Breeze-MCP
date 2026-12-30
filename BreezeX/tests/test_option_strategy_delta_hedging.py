from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from breezex import OptionStrategyEngine, StrategyEngine, ValidationError
from checks.check_option_strategy_delta_hedging import bind, market
from checks.check_strategy_recovery import fresh_client


class DeltaHedgeTests(TestCase):
    def setUp(self):
        self.bot, self.client, self.prices, self.poll = self.enterContext(market())
        self.book = self.client._stream.ticks.paper
        self.call, self.put = bind(self.bot, self.client, self.prices, direction="LONG", lots=2)

    def configure(self, **kwargs):
        settings = dict(max_lots=2, risk_free_rate=.06, iv=.2)
        config = self.bot.set_delta_hedging("trend", **{**settings, **kwargs})
        self.future = config["contract"]["symbol"]
        self.prices[self.future] = 25020

    def state(self):
        return self.bot.get_delta_hedging("trend")

    def test_entry_and_full_exit(self):
        self.configure(max_lots=1)
        self.bot.start()
        event = self.poll(0, 25700)["execution"]
        self.assertEqual(event["legs"]["delta_hedge"]["side"], "SELL")
        self.assertEqual(self.state()["lots"], -1)
        self.assertEqual(self.book.open_costs[self.future, "NFO"][0], -65)
        self.prices[self.future] = 25010
        result = self.poll(1, 24950)["execution"]
        self.assertEqual(result["gross_pnl"], 650)
        self.assertFalse(self.book.open_costs)
        self.assertEqual(self.state()["units"], 0)

    def test_adjust_increments_reverse_and_risk_ownership(self):
        self.configure()
        self.bot.set_strategy_risk("trend", max_positions=3)
        self.bot.start()
        self.poll(0, 25000)
        for spot, size, lots in ((25300, 65, -1), (25700, 65, -2), (24300, 260, 2)):
            self.prices[self.future] = spot+20
            report = self.poll(0, spot)["execution"]
            self.assertEqual((report["action"], report["quantity"]), ("HEDGE", size))
            self.assertEqual(self.state()["lots"], lots)
            self.assertEqual(self.bot.get_risk_status("trend")["positions"], 3)
        self.assertEqual(self.bot.get_reentry_status("trend")["trades_today"], 1)
        self.assertEqual(self.bot.get_execution_journal("trend")[-1]["trigger"], "DELTA_HEDGE")
        self.assertIsNone(self.poll(0, 24300))

    def test_risk_limit_blocks_extra_contract(self):
        self.configure()
        self.bot.set_strategy_risk("trend", max_positions=2)
        self.bot.start()
        self.poll(0, 25000)
        report = self.poll(0, 25700)["execution"]
        self.assertEqual(report["reason"], "STRATEGY_MAX_POSITIONS")
        self.assertEqual(self.state()["units"], 0)
        self.assertEqual(len(self.book.orders), 2)

    def test_nonzero_target_and_leg_exit(self):
        self.configure(target_delta=65)
        self.bot.set_leg_protection("trend", "call", stoploss=5, exit_scope="LEG")
        self.bot.set_leg_protection("trend", "put", target=5, exit_scope="LEG")
        self.bot.start()
        self.poll(0, 25000)
        self.assertEqual(self.state()["lots"], 1)
        self.prices[self.call] = 95
        self.assertEqual(self.poll(0, 25000)["execution"]["remaining_legs"], ("put", "delta_hedge"))
        self.prices[self.put] = 85
        self.assertEqual(self.poll(0, 25000)["reason"], "LEG_TARGET")
        self.assertFalse(self.book.open_costs)

    def test_required_hedge_missing_blocks_all(self):
        self.configure()
        del self.prices[self.future]
        self.bot.start()
        self.assertEqual(self.poll(0, 25700)["execution"]["status"], "BLOCKED")
        self.assertFalse(self.book.orders)
        self.assertFalse(self.book.open_costs)

    def test_band_and_cooldown(self):
        self.configure(delta_band=100, cooldown_seconds=90)
        self.bot.start()
        self.poll(0, 25000)
        self.assertIsNone(self.poll(0, 25300))
        self.assertEqual(self.poll(0, 25700)["execution"]["status"], "FILLED")
        self.assertIsNone(self.poll(0, 25000))
        self.assertEqual(self.state()["lots"], -2)
        self.assertEqual(self.poll(2, 25000)["execution"]["action"], "HEDGE")
        self.assertEqual(self.state()["lots"], 0)

    def test_synthetic_and_premium_exit(self):
        plan = OptionStrategyEngine().synthetic_futures("NIFTY", strike=25000)
        self.bot.clear_auto_execution("trend")
        self.bot.set_multileg_execution("trend", self.client, **plan.to_automation_kwargs())
        self.configure()
        self.bot.set_combined_premium_protection("trend", target=10)
        self.bot.start()
        self.poll(0, 25000)
        self.assertAlmostEqual(self.state()["net_delta"], 0)
        self.prices[self.future] = 25200
        self.assertIsNone(self.poll(0, 25000))
        self.prices[self.call] = 110
        event = self.poll(0, 25000)
        self.assertEqual(event["reason"], "PREMIUM_TARGET")
        self.assertEqual(event["gross_pnl"], (10-180)*65)
        self.assertFalse(self.book.open_costs)

    def test_external_option_close_cleans_up_future(self):
        self.configure()
        self.bot.start()
        self.poll(0, 25700)
        for symbol in (self.call, self.put):
            self.client.exit_position(symbol, price=90, paper_price=90)
        self.assertEqual(self.poll(0, 25700)["reason"], "OPTIONS_CLOSED")
        self.assertFalse(self.book.open_costs)

    def test_option_price_inversion_and_missing_quotes(self):
        self.configure(iv=None)
        self.bot.start()
        self.assertEqual(self.poll(0, 25000)["execution"]["status"], "FILLED")
        del self.prices[self.put]
        self.assertEqual(self.poll(0, 25300)["execution"]["status"], "BLOCKED")
        self.assertEqual(len(self.book.orders), 2)

    def test_recovery_and_clear(self):
        self.configure()
        self.bot.clear_delta_hedging("trend")
        self.assertIsNone(self.state())
        self.configure()
        self.bot.start()
        self.poll(0, 25700)
        path = Path(self.enterContext(TemporaryDirectory())) / "hedge.sqlite"
        self.bot.save_state(path)
        fresh = fresh_client(self.client)
        restored = StrategyEngine.restore_state(path, client=fresh)
        self.assertEqual(restored.get_delta_hedging("trend"), self.state())
        self.assertEqual(fresh.get_net_quantity(self.future, mode="PAPER"), -130)

    def test_bad_settings_and_live_guard(self):
        for options in (dict(max_lots=True), dict(max_lots=0), dict(iv=0), dict(delta_band=-1),
                        dict(cooldown_seconds=-.1), dict(target_delta=float("nan"))):
            with self.assertRaises(ValidationError):
                self.configure(**options)
        self.configure()
        self.bot.start()
        with self.assertRaises(ValidationError):
            self.bot.clear_delta_hedging("trend")
        self.client.set_trading_mode("LIVE", confirm_live=True)
        with self.assertRaises(ValidationError):
            self.poll(0, 25700)
        self.assertFalse(self.book.orders)
