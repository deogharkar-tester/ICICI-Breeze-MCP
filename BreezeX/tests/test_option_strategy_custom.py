from unittest import TestCase

from breezex import BreezeX, OptionLeg, OptionStrategyEngine, ValidationError
from checks.check_option_strategy_custom import butterflies, market


class CustomStrategyTests(TestCase):
    def setUp(self):
        self.engine = OptionStrategyEngine()

    def test_named_mapping_and_legacy_api(self):
        legs = {"a": dict(instrument="CE", direction="LONG"),
                "b": dict(instrument="PE", direction="SHORT")}
        plan = self.engine.custom_strategy(" nifty ", name="Pair", legs=legs)
        self.assertEqual(plan, BreezeX.custom_strategy("NIFTY", name="Pair", legs=legs))
        self.assertEqual(plan, self.engine.build_multileg_strategy("Pair", "NIFTY", legs=legs))
        legs["a"]["lots"] = 5
        self.assertEqual(plan.legs[0].lots, 1)
        with self.assertRaises(ValidationError):
            self.engine.build_multileg_strategy("Pair", "NIFTY", legs={"a": legs["a"]})

    def test_order_and_defaults(self):
        explicit = OptionLeg("put", "PE", "SHORT", strike=24950)
        plan = self.engine.custom_strategy("NIFTY", lots=3, expiry="NEXT", legs=[
            dict(instrument="CE", direction="LONG", delta=.5),
            explicit,
            dict(name="wing", instrument="CE", direction="SHORT", premium=50, lots=2),
        ])
        self.assertEqual(list(plan.get_legs()), ["leg_1", "put", "wing"])
        self.assertEqual([(leg.expiry, leg.lots) for leg in plan.legs], [(1, 3), (0, 1), (1, 2)])
        self.assertEqual([leg.strike for leg in plan.legs], ["DELTA", 24950, "PREMIUM"])

    def test_large_generator(self):
        plan = self.engine.custom_strategy("NIFTY", legs=(
            dict(instrument="CE", direction="LONG", strike=i) for i in range(1, 1001)))
        self.assertEqual(len(plan.legs), 1000)
        self.assertEqual(plan.legs[-1].name, "leg_1000")
        self.assertEqual(len(plan.to_automation_kwargs()["legs"]), 1000)

    def test_incremental_and_immutable(self):
        empty = self.engine.custom_strategy("NIFTY")
        one = empty.add_leg("first", instrument="CE", direction="LONG")
        two = one.add_leg("second", instrument="PE", direction="LONG")
        changed = two.update_leg("second", lots=2)
        self.assertEqual(changed.remove_leg("second"), one)
        self.assertEqual(empty.legs, ())
        self.assertEqual(two.legs[-1].lots, 1)
        with self.assertRaises(ValidationError):
            one.to_automation_kwargs()
        with self.assertRaises(ValidationError):
            two.update_leg("second", instrument="CE")
        self.assertEqual(two.legs[-1].instrument, "PE")

    def test_rejected_inputs(self):
        leg = dict(instrument="CE", direction="LONG")
        for legs in ([], {}, 1, "CE", [None], [leg, leg], [leg, dict(leg, name="LEG_1", strike=24500)],
                     [dict(leg, name="bad name")], [dict(leg, typo=True)], [dict(leg, instrument="FUT")],
                     [dict(leg, strike="WING")], [leg, dict(leg, lots=0, strike=24000)]):
            with self.subTest(legs=legs), self.assertRaises(ValidationError):
                self.engine.custom_strategy("NIFTY", legs=legs)

    def test_distinct_selectors_resolving_to_same_contract(self):
        plan = self.engine.custom_strategy("NIFTY", legs=[
            dict(instrument="CE", direction="LONG"), dict(instrument="CE", direction="SHORT", strike=25000)])
        with market() as (_, client, _, _), self.assertRaisesRegex(ValidationError, "same contract"):
            plan.pin_contracts(client, spot_price=25000)

    def test_cross_expiry_planning_only(self):
        plan = self.engine.custom_strategy("NIFTY", legs=[
            dict(instrument="CE", direction="LONG", strike=25000, expiry="NEXT"),
            dict(instrument="CE", direction="SHORT", strike=25000)])
        with market() as (_, client, _, _):
            fixed = plan.pin_contracts(client)
            with self.assertRaisesRegex(ValidationError, "shared expiry"):
                fixed.to_automation_kwargs()
            prices = {r["symbol"]: 100 for r in fixed.resolve_legs(client).values()}
            with self.assertRaisesRegex(ValidationError, "same date"):
                fixed.get_expiry_payoff(client, premiums=prices)

    def test_six_leg_paper_basket(self):
        plan = butterflies()
        with market() as (bot, client, prices, poll):
            rows = plan.resolve_legs(client)
            prices.update({row["symbol"]: price for row, price in
                           zip(rows.values(), (110, 70, 40, 40, 70, 110), strict=True)})
            report = plan.get_expiry_payoff(client, premiums=prices)
            self.assertEqual(report["breakevens"], [24960, 25040])
            self.assertEqual((report["max_profit"], report["max_loss"]), (5200, 1300))
            self.assertIn(plan.name, plan.plot_payoff(client, premiums=prices))
            margins = {"CE_25000": 10000, "PE_25000": 10000}
            self.assertEqual(plan.get_margin(client, premiums=prices, margin_per_lot=margins), 59500)
            bot.set_multileg_execution("trend", client, **plan.to_automation_kwargs())
            bot.start()
            for minute, spot in enumerate((25050, 24950)):
                event = poll(minute, spot)["execution"]
                self.assertEqual(event["status"], "FILLED")
                self.assertEqual(event["action"], ("ENTRY", "EXIT")[minute])
                self.assertEqual(list(event["legs"]), list(rows))
                for name, row in rows.items():
                    self.assertEqual(event["legs"][name]["quantity"], abs(row["units"]))
                    self.assertEqual(event["legs"][name]["side"],
                                     "BUY" if (row["units"] > 0) == (minute == 0) else "SELL")
