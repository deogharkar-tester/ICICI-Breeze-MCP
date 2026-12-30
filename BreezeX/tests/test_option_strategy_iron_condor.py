from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, OptionStrategyEngine, ValidationError
from breezex.instrument_frame import _frame
from checks.check_option_strategy_iron_condor import market, wings


class IronCondorTests(TestCase):
    def setUp(self):
        self.bot, self.client, self.prices, self.poll = self.enterContext(market(download=wings))
        self.engine = OptionStrategyEngine()
        self.plan = self.engine.iron_condor("NIFTY")
        self.strikes = [24900, 24950, 25050, 25100]

    def test_offline_defaults_and_client(self):
        engine = OptionStrategyEngine(expiry="CURRENT_WEEK", lots=2)
        plan = engine.iron_condor(" nifty ", name="Demo")
        self.assertEqual(plan, BreezeX.iron_condor("NIFTY", lots=2, expiry="CURRENT_WEEK", name="Demo"))
        self.assertEqual(plan.to_dict()["strategy_type"], "IRON_CONDOR")
        self.prices["NIFTY"] = 25000
        rows = plan.resolve_legs(self.client)
        self.client.get_cached_tick.assert_called_once()
        self.assertEqual([r["strike"] for r in rows.values()], self.strikes)
        self.assertEqual([r["units"] for r in rows.values()], [130, -130, -130, 130])

    def test_steps_and_distance(self):
        for args, expected in ((dict(short_steps=2), [24850, 24900, 25100, 25150]),
                               (dict(wing_steps=2), [24850, 24950, 25050, 25150]),
                               (dict(hedge_distance=100), [24850, 24950, 25050, 25150])):
            plan = self.engine.iron_condor("NIFTY", **args)
            rows = plan.resolve_legs(self.client, spot_price=25000)
            self.assertEqual([r["strike"] for r in rows.values()], expected)

    def test_delta_and_exact_wings(self):
        plan = self.engine.iron_condor("NIFTY", short_delta=.2, tolerance=.02, hedge_distance=50)
        fixed = self.engine.iron_condor("NIFTY", strikes=self.strikes)
        rows = fixed.resolve_legs(self.client)
        deltas = {rows["short_put"]["symbol"]: -.21, rows["short_call"]["symbol"]: .19}
        selected = plan.pin_contracts(self.client, deltas=deltas, spot_price=25000)
        self.assertEqual([leg.strike for leg in selected.legs], self.strikes)
        self.assertTrue(all(leg.hedge_distance is None for leg in selected.legs))
        with self.assertRaises(ValidationError):
            plan.resolve_legs(self.client, deltas=deltas, spot_price=25060)

    def test_fixed_unequal_wings(self):
        plan = self.engine.iron_condor("NIFTY", strikes=[24850, 24950, 25050, 25100])
        rows = plan.resolve_legs(self.client)
        self.client.get_cached_tick.assert_not_called()
        prices = {r["symbol"]: p for r, p in zip(rows.values(), [25, 35, 40, 30])}
        report = plan.get_expiry_payoff(self.client, premiums=prices, total_costs=65)
        self.assertEqual(report["max_loss"], 5265)
        self.assertEqual(report["max_profit"], 1235)
        self.assertEqual(report["breakevens"], [24931, 25069])
        self.assertIn("NIFTY Iron Condor", plan.plot_payoff(self.client, premiums=prices))
        self.assertEqual(plan.get_margin(self.client, premiums=prices,
                         margin_per_lot={"short_put": 12000, "short_call": 13000}), 28575)

    def test_invalid_parameters(self):
        for args in (dict(lots=0), dict(wing_steps=True), dict(short_steps=-1), dict(mode="LIVE"),
                     dict(short_delta=.2, short_steps=2), dict(tolerance=.05), dict(hedge_distance=0),
                     dict(hedge_distance=100, wing_steps=2), dict(strikes=[1, 2, 3]),
                     dict(strikes=[1, 2, 2, 4]), dict(strikes=[4, 3, 2, 1]),
                     dict(strikes=self.strikes, short_delta=.2)):
            with self.subTest(args=args), self.assertRaises(ValidationError):
                self.engine.iron_condor("NIFTY", **args)

    def test_no_partial_or_mismatched_baskets(self):
        for args in (dict(hedge_distance=25), dict(wing_steps=3), dict(expiry=1)):
            with self.assertRaises(ValidationError):
                self.engine.iron_condor("NIFTY", **args).resolve_legs(self.client, spot_price=25000)
        frame = _frame(self.client._instrument_dir).copy()
        frame.loc[frame.strike_price == 24900, "lot_size"] = 50
        with patch("breezex.option_selection._frame", return_value=frame):
            with self.assertRaisesRegex(ValidationError, "lot sizes"):
                self.plan.resolve_legs(self.client, spot_price=25000)

    def test_edit_guards(self):
        for changes in (dict(direction="LONG"), dict(expiry=1), dict(lots=3), dict(strike="ATM")):
            with self.assertRaises(ValidationError):
                self.plan.update_leg("short_put", **changes)
        with self.assertRaises(ValidationError):
            self.plan.remove_leg("long_put")

    def test_pinned_round_trip(self):
        with self.assertRaises(ValidationError):
            self.plan.to_automation_kwargs()
        fixed = self.plan.pin_contracts(self.client, spot_price=25000)
        self.bot.set_multileg_execution("trend", self.client, **fixed.to_automation_kwargs())
        rows = self.bot.preview_multileg_contracts("trend", spot_price=25050)
        self.assertEqual([r["contract"]["strike"] for r in rows.values()], self.strikes)
        self.prices.update({r["contract"]["symbol"]: 35 for r in rows.values()})
        self.bot.start()
        for minute, spot in enumerate((25050, 24950)):
            event = self.poll(minute, spot)["execution"]
            self.assertEqual(event["status"], "FILLED")
            self.assertEqual(event["action"], ("ENTRY", "EXIT")[minute])
            self.assertEqual([leg["side"] for leg in event["legs"].values()],
                             ["SELL", "BUY", "BUY", "SELL"] if minute else ["BUY", "SELL", "SELL", "BUY"])
