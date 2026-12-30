from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, OptionStrategyEngine, ValidationError
from breezex.instrument_frame import _frame
from checks.check_strategy_fno import market


class StrangleTests(TestCase):
    def setUp(self):
        self.bot, self.client, self.prices, self.poll = self.enterContext(market())
        self.engine = OptionStrategyEngine()

    def test_defaults_and_client_shortcut(self):
        engine = OptionStrategyEngine(lots=2, expiry="CURRENT_WEEK")
        plan = engine.strangle(" nifty ", direction="short", steps=2, name="Example")
        self.assertEqual(plan, BreezeX.strangle("NIFTY", direction="SHORT", steps=2,
                                                name="Example", lots=2, expiry="CURRENT_WEEK"))
        self.assertEqual(plan.to_dict()["strategy_type"], "STRANGLE")
        self.assertTrue(all(l.strike == "OTM" and l.steps == 2 and l.lots == 2 for l in plan.legs))
        self.assertEqual(self.engine.strangle("NIFTY").name, "NIFTY Long Strangle")

    def test_cached_selection(self):
        self.prices["NIFTY"] = 25000
        rows = self.engine.strangle("NIFTY", lots=2).resolve_legs(self.client)
        self.client.get_cached_tick.assert_called_once()
        self.assertEqual((rows["put"]["strike"], rows["call"]["strike"]), (24950, 25050))
        self.assertEqual([row["units"] for row in rows.values()], [130, 130])

    def test_explicit_pair(self):
        plan = self.client.strangle("NIFTY", direction="short", put_strike="24950", call_strike=25050)
        rows = plan.resolve_legs(self.client)
        self.client.get_cached_tick.assert_not_called()
        self.assertEqual([row["units"] for row in rows.values()], [-65, -65])
        self.assertEqual(plan.to_automation_kwargs()["legs"]["put"]["strike"], "24950")

    def test_invalid_pair(self):
        for args in (dict(direction="SELL"), dict(steps=True), dict(steps=0), dict(lots=-1),
                     dict(put_strike=24950), dict(call_strike=25000, put_strike=25000),
                     dict(call_strike=24950, put_strike=25050), dict(mode="LIVE"),
                     dict(call_strike=25050, put_strike=24950, steps=2)):
            with self.subTest(args=args), self.assertRaises(ValidationError):
                self.engine.strangle("NIFTY", **args)
        plan = self.engine.strangle("NIFTY")
        for edit in (dict(lots=2), dict(expiry=1), dict(direction="SHORT"), dict(strike="ATM")):
            with self.assertRaises(ValidationError):
                plan.update_leg("call", **edit)
        with self.assertRaises(ValidationError):
            plan.remove_leg("call")

    def test_invalid_listing(self):
        for args in (dict(steps=2), dict(expiry=1), dict(put_strike=24900, call_strike=25050)):
            with self.assertRaises(ValidationError):
                self.engine.strangle("NIFTY", **args).resolve_legs(self.client, spot_price=25000)
        frame = _frame(self.client._instrument_dir).copy()
        frame.loc[frame.option_type == "PE", "lot_size"] = 33
        with patch("breezex.option_selection._frame", return_value=frame):
            with self.assertRaisesRegex(ValidationError, "lot sizes"):
                self.engine.strangle("NIFTY").resolve_legs(self.client, spot_price=25000)

    def test_costs_margin_and_chart(self):
        for direction in ("LONG", "SHORT"):
            plan = self.engine.strangle("NIFTY", direction=direction).pin_contracts(self.client, spot_price=25000)
            rows = plan.resolve_legs(self.client)
            prices = {rows["call"]["symbol"]: 70, rows["put"]["symbol"]: 60}
            report = plan.get_expiry_payoff(self.client, premiums=prices, total_costs=65)
            self.assertIn(plan.name, plan.plot_payoff(self.client, premiums=prices))
            if direction == "LONG":
                self.assertEqual(report["breakevens"], [24819, 25181])
                self.assertEqual(report["max_loss"], 8515)
                self.assertTrue(report["max_profit"].is_infinite())
                self.assertEqual(plan.get_margin(self.client, premiums=prices), 8450)
            else:
                self.assertEqual(report["breakevens"], [24821, 25179])
                self.assertEqual(report["max_profit"], 8385)
                self.assertTrue(report["max_loss"].is_infinite())
                self.assertEqual(plan.get_margin(self.client, premiums=prices,
                                                 margin_per_lot={"call": 20000, "put": 19000}), 39000)

    def test_paper_round_trip(self):
        draft = self.engine.strangle("NIFTY", direction="SHORT")
        with self.assertRaises(ValidationError):
            draft.to_automation_kwargs()
        plan = draft.pin_contracts(self.client, spot_price=25000)
        self.bot.set_multileg_execution("trend", self.client, **plan.to_automation_kwargs())
        rows = self.bot.preview_multileg_contracts("trend", spot_price=25050)
        self.assertEqual({row["contract"]["strike"] for row in rows.values()}, {24950, 25050})
        self.prices.update({row["contract"]["symbol"]: 70 for row in rows.values()})
        self.bot.start()
        for minute, spot in enumerate((25050, 24950)):
            event = self.poll(minute, spot)["execution"]
            self.assertEqual(event["status"], "FILLED")
            self.assertEqual({leg["side"] for leg in event["legs"].values()}, {("SELL", "BUY")[minute]})
