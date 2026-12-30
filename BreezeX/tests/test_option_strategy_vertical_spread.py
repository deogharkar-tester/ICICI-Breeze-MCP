from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, OptionStrategyEngine, ValidationError
from breezex.instrument_frame import _frame
from checks.check_option_strategy_iron_condor import market, wings


class VerticalSpreadTests(TestCase):
    def setUp(self):
        self.bot, self.client, self.prices, self.poll = self.enterContext(market(download=wings))
        self.engine = OptionStrategyEngine()

    def test_offline_and_client_shortcut(self):
        engine = OptionStrategyEngine(lots=2, expiry="CURRENT_WEEK")
        plan = engine.vertical_spread(" nifty ", direction="bear_put", name="Example")
        self.assertEqual(plan, BreezeX.vertical_spread("NIFTY", direction="BEAR_PUT", name="Example",
                                                       lots=2, expiry="CURRENT_WEEK"))
        self.assertEqual(plan.to_dict()["strategy_type"], "BEAR_PUT")
        self.assertEqual(self.engine.vertical_spread("NIFTY").name, "NIFTY Bull Call Spread")

    def test_multi_step_and_width(self):
        self.prices["NIFTY"] = 25000
        for direction, short in (("BULL_CALL", 25100), ("BEAR_PUT", 24900)):
            for settings in (dict(steps=2), dict(width=100)):
                plan = self.engine.vertical_spread("NIFTY", direction=direction, lots=2, **settings)
                rows = plan.resolve_legs(self.client)
                self.assertEqual([r["strike"] for r in rows.values()], [25000, short])
                self.assertEqual([r["units"] for r in rows.values()], [130, -130])

    def test_fixed_strikes_need_no_spot(self):
        for direction, pair in (("BULL_CALL", [24950, 25050]), ("BEAR_PUT", [25050, 24950])):
            manual = self.engine.vertical_spread("NIFTY", direction=direction, strikes=[24950, 25050])
            relative = self.engine.vertical_spread("NIFTY", direction=direction, long_strike=pair[0], width=100)
            self.assertEqual(manual.resolve_legs(self.client), relative.resolve_legs(self.client))
            self.assertEqual([leg.strike for leg in manual.legs], pair)
        self.client.get_cached_tick.assert_not_called()

    def test_invalid_parameters(self):
        for args in (dict(direction="LONG"), dict(steps=False), dict(steps=0), dict(width=-1),
                     dict(width=50, steps=2), dict(strikes=[1, 1]), dict(strikes=[2, 1]),
                     dict(strikes=[1, 2], width=50), dict(strikes=[1, 2], long_strike=1),
                     dict(strikes=[1]), dict(mode="LIVE"), dict(long_strike="OTM")):
            with self.subTest(args=args), self.assertRaises(ValidationError):
                self.engine.vertical_spread("NIFTY", **args)

    def test_structural_edits(self):
        plan = self.engine.vertical_spread("NIFTY", strikes=[25000, 25050])
        for edit in (dict(strike=24950), dict(instrument="PE"), dict(lots=2), dict(expiry=1),
                     dict(direction="LONG")):
            with self.assertRaises(ValidationError):
                plan.update_leg("short_call", **edit)
        with self.assertRaises(ValidationError):
            plan.remove_leg("long_call")

    def test_unavailable_or_inconsistent_contracts(self):
        for settings in (dict(width=25), dict(steps=4), dict(expiry=1)):
            with self.assertRaises(ValidationError):
                self.engine.vertical_spread("NIFTY", **settings).resolve_legs(self.client, spot_price=25000)
        frame = _frame(self.client._instrument_dir).copy()
        frame.loc[frame.strike_price == 25050, "lot_size"] = 50
        with patch("breezex.option_selection._frame", return_value=frame):
            with self.assertRaisesRegex(ValidationError, "lot sizes"):
                self.engine.vertical_spread("NIFTY").resolve_legs(self.client, spot_price=25000)

    def test_payoff_costs_margin_and_chart(self):
        for direction, breakeven in (("BULL_CALL", 25031), ("BEAR_PUT", 24969)):
            draft = self.engine.vertical_spread("NIFTY", direction=direction)
            fixed = draft.pin_contracts(self.client, spot_price=25000)
            rows = fixed.resolve_legs(self.client)
            prices = {r["symbol"]: 100 if r["direction"] == "LONG" else 70 for r in rows.values()}
            report = fixed.get_expiry_payoff(self.client, premiums=prices, total_costs=65)
            self.assertEqual(report["max_profit"], 1235)
            self.assertEqual(report["max_loss"], 2015)
            self.assertEqual(report["breakevens"], [breakeven])
            self.assertEqual(fixed.get_margin(self.client, premiums=prices,
                                              margin_per_lot={fixed.legs[1].name: 12000}), 18500)
            self.assertIn(fixed.name, fixed.plot_payoff(self.client, premiums=prices))

    def test_paper_round_trips(self):
        for direction in ("BULL_CALL", "BEAR_PUT"):
            with self.subTest(direction=direction), market() as (bot, client, prices, poll):
                draft = self.engine.vertical_spread("NIFTY", direction=direction)
                with self.assertRaises(ValidationError):
                    draft.to_automation_kwargs()
                fixed = draft.pin_contracts(client, spot_price=25000)
                bot.set_multileg_execution("trend", client, **fixed.to_automation_kwargs())
                prices.update({r["symbol"]: 50 for r in fixed.resolve_legs(client).values()})
                bot.start()
                for minute, spot in enumerate((25050, 24950)):
                    event = poll(minute, spot)["execution"]
                    self.assertEqual(event["status"], "FILLED")
                    self.assertEqual(event["action"], ("ENTRY", "EXIT")[minute])
                    self.assertEqual([r["side"] for r in event["legs"].values()],
                                     ["SELL", "BUY"] if minute else ["BUY", "SELL"])
