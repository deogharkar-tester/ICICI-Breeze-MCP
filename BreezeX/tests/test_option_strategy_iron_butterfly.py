from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, OptionStrategyEngine, ValidationError
from breezex.instrument_frame import _frame
from checks.check_option_strategy_iron_condor import market, wings


class IronButterflyTests(TestCase):
    def setUp(self):
        self.bot, self.client, self.prices, self.poll = self.enterContext(market(download=wings))
        self.engine = OptionStrategyEngine()
        self.plan = self.engine.iron_butterfly("NIFTY", hedge_distance=100)

    def test_configuration_and_default_wings(self):
        engine = OptionStrategyEngine(expiry="CURRENT_WEEK", lots=2)
        plan = engine.iron_butterfly(" nifty ", name="Practice")
        self.assertEqual(plan, BreezeX.iron_butterfly("NIFTY", expiry="CURRENT_WEEK", lots=2, name="Practice"))
        self.assertEqual(plan.to_dict()["strategy_type"], "IRON_BUTTERFLY")
        self.prices["NIFTY"] = 25025
        rows = plan.resolve_legs(self.client)
        self.client.get_cached_tick.assert_called_once()
        self.assertEqual([r["strike"] for r in rows.values()], [24950, 25000, 25000, 25050])
        self.assertEqual([r["units"] for r in rows.values()], [130, -130, -130, 130])

    def test_common_strike_with_missing_put(self):
        frame = _frame(self.client._instrument_dir)
        partial = frame[~((frame.option_type == "PE") & (frame.strike_price == 25000))]
        with patch("breezex.option_selection._frame", return_value=partial):
            rows = self.plan.resolve_legs(self.client, spot_price=25000)
        self.assertEqual([r["strike"] for r in rows.values()], [24850, 24950, 24950, 25050])

    def test_fixed_centre_does_not_need_spot(self):
        plan = self.client.iron_butterfly("NIFTY", strike=25000, wing_steps=2)
        rows = plan.resolve_legs(self.client)
        self.client.get_cached_tick.assert_not_called()
        self.assertEqual([r["strike"] for r in rows.values()], [24900, 25000, 25000, 25100])

    def test_invalid_arguments(self):
        for args in (dict(wing_steps=False), dict(wing_steps=0), dict(hedge_distance=-5),
                     dict(wing_steps=2, hedge_distance=50), dict(strike="OTM"), dict(mode="LIVE"),
                     dict(strikes=[24900, 25000]), dict(strikes=[24900, 25000, 25000]),
                     dict(strikes=[25000, 24900, 25100]), dict(strikes=[1, 2, 3], strike=2)):
            with self.subTest(args=args), self.assertRaises(ValidationError):
                self.engine.iron_butterfly("NIFTY", **args)

    def test_incomplete_or_inconsistent_contracts(self):
        for args in (dict(expiry=1), dict(wing_steps=4), dict(hedge_distance=25)):
            with self.assertRaises(ValidationError):
                self.engine.iron_butterfly("NIFTY", **args).resolve_legs(self.client, spot_price=25000)
        frame = _frame(self.client._instrument_dir).copy()
        frame.loc[frame.strike_price == 24900, "lot_size"] = 50
        with patch("breezex.option_selection._frame", return_value=frame):
            with self.assertRaisesRegex(ValidationError, "lot sizes"):
                self.plan.resolve_legs(self.client, spot_price=25000)

    def test_template_edits(self):
        for change in (dict(strike=25050), dict(direction="LONG"), dict(expiry=1), dict(lots=2)):
            with self.assertRaises(ValidationError):
                self.plan.update_leg("short_put", **change)
        with self.assertRaises(ValidationError):
            self.plan.remove_leg("long_call")

    def test_unequal_wings_costs_margin_and_chart(self):
        fixed = self.engine.iron_butterfly("NIFTY", strikes=[24850, 25000, 25100])
        legs = fixed.resolve_legs(self.client)
        prices = {r["symbol"]: p for r, p in zip(legs.values(), [30, 65, 70, 35])}
        report = fixed.get_expiry_payoff(self.client, premiums=prices, total_costs=65)
        self.assertEqual(report["max_profit"], 4485)
        self.assertEqual(report["max_loss"], 5265)
        self.assertEqual(report["breakevens"], [24931, 25069])
        self.assertEqual(fixed.get_margin(self.client, premiums=prices,
                                          margin_per_lot={"short_put": 12000, "short_call": 13000}), 29225)
        self.assertIn("NIFTY Iron Butterfly", fixed.plot_payoff(self.client, premiums=prices))

    def test_paper_entry_and_exit(self):
        with self.assertRaises(ValidationError):
            self.plan.to_automation_kwargs()
        fixed = self.plan.pin_contracts(self.client, spot_price=25000)
        self.bot.set_multileg_execution("trend", self.client, **fixed.to_automation_kwargs())
        rows = self.bot.preview_multileg_contracts("trend", spot_price=25050)
        self.assertEqual([r["contract"]["strike"] for r in rows.values()], [24900, 25000, 25000, 25100])
        self.prices.update({r["contract"]["symbol"]: 50 for r in rows.values()})
        self.bot.start()
        for minute, spot in enumerate((25050, 24950)):
            event = self.poll(minute, spot)["execution"]
            self.assertEqual(event["status"], "FILLED")
            self.assertEqual(event["action"], ("ENTRY", "EXIT")[minute])
            self.assertEqual([leg["side"] for leg in event["legs"].values()],
                             ["SELL", "BUY", "BUY", "SELL"] if minute else ["BUY", "SELL", "SELL", "BUY"])
