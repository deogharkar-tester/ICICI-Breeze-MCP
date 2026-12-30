from decimal import Decimal
from unittest import TestCase

from breezex import BreezeX, OptionStrategyEngine, ValidationError
from checks.check_option_strategy_iron_condor import market, wings


class RatioSpreadTests(TestCase):
    def setUp(self):
        self.engine = OptionStrategyEngine()
        _, self.client, _, _ = self.enterContext(market(download=wings))

    def test_defaults_and_shortcut(self):
        plan = self.engine.ratio_spread(" nifty ")
        self.assertEqual(plan, BreezeX.ratio_spread("NIFTY", instrument="call", ratio=[1, 2]))
        self.assertEqual(plan.to_dict()["strategy_type"], "CALL_RATIO")
        self.assertEqual([leg.lots for leg in plan.legs], [1, 2])

    def test_custom_ratios_and_strikes(self):
        for side, outer in (("CE", 25100), ("PE", 24900)):
            for direction, sign in (("RATIO", 1), ("BACKSPREAD", -1)):
                for settings in (dict(steps=2), dict(strike=25000, width=100),
                                 dict(strikes=sorted([outer, 25000]))):
                    plan = self.engine.ratio_spread("NIFTY", instrument=side, direction=direction,
                                                    ratio=(2, 3), lots=2, **settings)
                    fixed = plan.pin_contracts(self.client, spot_price=25000)
                    rows = fixed.resolve_legs(self.client)
                    self.assertEqual({r["strike"]: r["units"] for r in rows.values()},
                                     {25000: sign * 260, outer: -sign * 390})

    def test_bad_inputs(self):
        invalid = [dict(ratio=r) for r in (None, 2, (1,), (2, 2), (2, 1), (0, 1), (True, 2),
                                          (1, 2.5), (1, 2, 3))]
        invalid.extend([dict(direction="LONG"), dict(instrument="FUT"), dict(strikes=[2, 1]),
                        dict(steps=2, width=50), dict(strike=25000, strikes=[24950, 25000])])
        for args in invalid:
            with self.subTest(args=args), self.assertRaises(ValidationError):
                self.engine.ratio_spread("NIFTY", **args)

    def test_invalid_edits(self):
        plan = self.engine.ratio_spread("NIFTY", instrument="PE", direction="BACKSPREAD",
                                        strikes=[24950, 25000])
        for change in (dict(lots=1), dict(expiry=1), dict(strike=25100), dict(direction="SHORT")):
            with self.assertRaises(ValidationError):
                plan.update_leg("long_put", **change)

    def test_extrema_and_breakevens(self):
        for side, roots, tail in (("CE", [25020, 25080], Decimal("Infinity")),
                                  ("PE", [24920, 24980], 1619800)):
            for direction in ("RATIO", "BACKSPREAD"):
                plan = self.engine.ratio_spread("NIFTY", instrument=side, direction=direction, strike=25000)
                rows = plan.resolve_legs(self.client)
                prices = {r["symbol"]: 100 if r["strike"] == 25000 else 40 for r in rows.values()}
                report = plan.get_expiry_payoff(self.client, premiums=prices)
                self.assertEqual(report["breakevens"], roots)
                self.assertEqual((report["max_profit"], report["max_loss"]),
                                 (1950, tail) if direction == "RATIO" else (tail, 1950))
                self.assertIn(plan.name, plan.plot_payoff(self.client, premiums=prices))

    def test_margin_and_costs(self):
        plan = self.engine.ratio_spread("NIFTY", strikes=[25000, 25050])
        rows = plan.resolve_legs(self.client)
        prices = {rows["long_call"]["symbol"]: 100, rows["short_call"]["symbol"]: 40}
        self.assertEqual(plan.get_margin(self.client, premiums=prices,
                                         margin_per_lot={"short_call": 12000}), 30500)
        report = plan.get_expiry_payoff(self.client, premiums=prices, total_costs=65)
        self.assertEqual(report["breakevens"], [25021, 25079])

    def test_paper_quantities(self):
        for direction, quantities in (("RATIO", [65, 130]), ("BACKSPREAD", [130, 65])):
            with market() as (bot, client, prices, poll):
                plan = self.engine.ratio_spread("NIFTY", direction=direction)
                with self.assertRaises(ValidationError):
                    plan.to_automation_kwargs()
                fixed = plan.pin_contracts(client, spot_price=25000)
                bot.set_multileg_execution("trend", client, **fixed.to_automation_kwargs())
                prices.update({r["symbol"]: 50 for r in fixed.resolve_legs(client).values()})
                bot.start()
                for minute, spot in enumerate((25050, 24950)):
                    event = poll(minute, spot)["execution"]
                    self.assertEqual(event["status"], "FILLED")
                    self.assertEqual([r["quantity"] for r in event["legs"].values()], quantities)
                    self.assertEqual([r["side"] for r in event["legs"].values()],
                                     ["SELL", "BUY"] if minute else ["BUY", "SELL"])
