from unittest import TestCase

from breezex import BreezeX, OptionStrategyEngine, ValidationError
from checks.check_option_strategy_iron_condor import market, wings


class CreditSpreadTests(TestCase):
    def setUp(self):
        self.engine = OptionStrategyEngine()

    def test_defaults_and_shortcut(self):
        plan = self.engine.credit_spread(" nifty ")
        self.assertEqual(plan.name, "NIFTY Bull Put Spread")
        self.assertEqual(plan, BreezeX.credit_spread("NIFTY", direction="bull_put"))
        self.assertEqual(plan.to_dict()["strategy_type"], "BULL_PUT")

    def test_hedge_first_for_all_selection_modes(self):
        with market(download=wings) as (_, client, _, _):
            for kind, hedge, side in (("BULL_PUT", 24900, "PE"), ("BEAR_CALL", 25100, "CE")):
                for settings in (dict(steps=2), dict(width=100), dict(short_strike=25000, steps=2),
                                 dict(strikes=sorted([hedge, 25000]))):
                    plan = self.engine.credit_spread("NIFTY", direction=kind, lots=2, **settings)
                    rows = plan.resolve_legs(client, spot_price=25000)
                    self.assertEqual([(r["instrument"], r["strike"], r["units"]) for r in rows.values()],
                                     [(side, hedge, 130), (side, 25000, -130)])

    def test_invalid_selection_and_edits(self):
        for settings in (dict(direction="BEAR_PUT"), dict(short_strike="OTM"), dict(width=0),
                         dict(steps=2, width=50), dict(strikes=[2, 1]), dict(strikes=[1, 1]),
                         dict(strikes=[1, 2], short_strike=2), dict(mode="LIVE")):
            with self.subTest(settings=settings), self.assertRaises(ValidationError):
                self.engine.credit_spread("NIFTY", **settings)
        with self.assertRaises(ValidationError):
            self.engine.vertical_spread("NIFTY", direction="BULL_PUT")
        fixed = self.engine.credit_spread("NIFTY", strikes=[24950, 25000])
        for edit in (dict(strike=25050), dict(lots=2), dict(expiry=1), dict(instrument="CE")):
            with self.assertRaises(ValidationError):
                fixed.update_leg("long_put", **edit)
        with market() as (_, client, _, _), self.assertRaises(ValidationError):
            self.engine.credit_spread("NIFTY", width=25).resolve_legs(client, spot_price=25000)

    def test_payoff_after_costs_and_margin(self):
        with market() as (_, client, _, _):
            for kind, root in (("BULL_PUT", 24971), ("BEAR_CALL", 25029)):
                plan = self.engine.credit_spread("NIFTY", direction=kind, short_strike=25000)
                rows = plan.resolve_legs(client)
                prices = {r["symbol"]: 100 if r["direction"] == "SHORT" else 70 for r in rows.values()}
                report = plan.get_expiry_payoff(client, premiums=prices, total_costs=65)
                self.assertEqual((report["max_profit"], report["max_loss"], report["breakevens"]),
                                 (1885, 1365, [root]))
                self.assertEqual(plan.get_margin(client, premiums=prices,
                                                 margin_per_lot={plan.legs[1].name: 12000}), 16550)
                self.assertIn(plan.name, plan.plot_payoff(client, premiums=prices))
            client.get_cached_tick.assert_not_called()

    def test_paper_round_trips(self):
        for kind in ("BULL_PUT", "BEAR_CALL"):
            with market() as (bot, client, prices, poll):
                plan = self.engine.credit_spread("NIFTY", direction=kind)
                with self.assertRaises(ValidationError):
                    plan.to_automation_kwargs()
                fixed = plan.pin_contracts(client, spot_price=25000)
                bot.set_multileg_execution("trend", client, **fixed.to_automation_kwargs())
                prices.update({r["symbol"]: 50 for r in fixed.resolve_legs(client).values()})
                bot.start()
                for minute, spot in enumerate((25050, 24950)):
                    event = poll(minute, spot)["execution"]
                    self.assertEqual(event["status"], "FILLED")
                    self.assertEqual(event["action"], ("ENTRY", "EXIT")[minute])
                    self.assertEqual([r["side"] for r in event["legs"].values()],
                                     ["SELL", "BUY"] if minute else ["BUY", "SELL"])
