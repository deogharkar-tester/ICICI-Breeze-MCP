import json
from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, OptionStrategyEngine, ValidationError
from breezex.instrument_frame import _frame
from checks.check_strategy_fno import market


class StraddleTests(TestCase):
    def setUp(self):
        self.bot, self.client, self.prices, self.poll = self.enterContext(market())
        self.engine = OptionStrategyEngine()

    def test_offline_defaults_and_overrides(self):
        engine = OptionStrategyEngine(lots=2, expiry="CURRENT_WEEK")
        with patch("socket.socket.connect", side_effect=AssertionError):
            draft = engine.straddle(" nifty ", direction="short", name="Test", lots=3)
            self.assertEqual(draft, BreezeX.straddle("NIFTY", name="Test", direction="SHORT",
                                                     lots=3, expiry="CURRENT_WEEK"))
        self.assertEqual([leg.instrument for leg in draft.legs], ["CE", "PE"])
        self.assertTrue(all(leg.direction == "SHORT" and leg.lots == 3 for leg in draft.legs))
        self.assertEqual(engine.get_strategy_config()["lots"], 2)
        self.assertEqual(json.loads(json.dumps(draft.to_dict()))["strategy_type"], "STRADDLE")

    def test_fixed_without_ticks(self):
        plan = self.client.straddle("NIFTY", strike="25050", direction="SHORT", lots=2)
        rows = plan.resolve_legs(self.client)
        self.assertTrue(all(r["strike"] == 25050 and r["units"] == -130 for r in rows.values()))
        self.client.get_cached_tick.assert_not_called()

    def test_shared_strike_lower_tie(self):
        frame = _frame(self.client._instrument_dir)
        partial = frame[~((frame.option_type == "PE") & (frame.strike_price == 25000))]
        self.prices["NIFTY"] = 25000
        with patch("breezex.option_selection._frame", return_value=partial):
            rows = self.engine.straddle("NIFTY").resolve_legs(self.client)
        self.assertEqual([r["strike"] for r in rows.values()], [24950, 24950])
        self.client.get_cached_tick.assert_called_once()

    def test_missing_pair_and_mismatched_lot(self):
        with self.assertRaisesRegex(ValidationError, "shared"):
            self.engine.straddle("NIFTY", expiry=1).resolve_legs(self.client, spot_price=25000)
        frame = _frame(self.client._instrument_dir).copy()
        frame.loc[frame.option_type == "PE", "lot_size"] = 15
        with patch("breezex.option_selection._frame", return_value=frame):
            with self.assertRaisesRegex(ValidationError, "lot sizes"):
                self.engine.straddle("NIFTY", strike=25000).resolve_legs(self.client)

    def test_reject_invalid_templates_and_asymmetric_edits(self):
        for changes in (dict(direction="BUY"), dict(strike="OTM"), dict(strike=0),
                        dict(mode="LIVE"), dict(lots=0), dict(name="")):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                self.engine.straddle("NIFTY", **changes)
        plan = self.engine.straddle("NIFTY")
        for changes in (dict(direction="SHORT"), dict(expiry=1), dict(lots=2), dict(strike=25000)):
            with self.assertRaises(ValidationError):
                plan.update_leg("put", **changes)
        with self.assertRaises(ValidationError):
            plan.remove_leg("call")

    def test_payoff_costs_and_margin(self):
        for direction in ("LONG", "SHORT"):
            plan = self.engine.straddle("NIFTY", direction=direction, strike=25000)
            legs = plan.resolve_legs(self.client)
            prices = {legs["call"]["symbol"]: 100, legs["put"]["symbol"]: 80}
            report = plan.get_expiry_payoff(self.client, premiums=prices, total_costs=65)
            if direction == "LONG":
                self.assertEqual(report["breakevens"], [24819, 25181])
                self.assertTrue(report["max_profit"].is_infinite())
                self.assertEqual(report["max_loss"], 11765)
                self.assertEqual(plan.get_margin(self.client, premiums=prices), 11700)
            else:
                self.assertEqual(report["breakevens"], [24821, 25179])
                self.assertTrue(report["max_loss"].is_infinite())
                self.assertEqual(report["max_profit"], 11635)
                self.assertEqual(plan.get_margin(self.client, premiums=prices,
                                                 margin_per_lot={"call": 20000, "put": 19000}), 39000)

    def test_pinned_paper_execution(self):
        draft = self.engine.straddle("NIFTY")
        with self.assertRaises(ValidationError):
            draft.to_automation_kwargs()
        plan = draft.pin_contracts(self.client, spot_price=25000)
        self.bot.set_multileg_execution("trend", self.client, **plan.to_automation_kwargs())
        rows = self.bot.preview_multileg_contracts("trend", spot_price=25050)
        self.assertEqual({r["contract"]["strike"] for r in rows.values()}, {25000})
        self.assertFalse(self.client._stream.ticks.paper.orders)
        self.prices.update({row["contract"]["symbol"]: 100 for row in rows.values()})
        self.bot.start()
        for minute, spot in enumerate((25050, 24950)):
            event = self.poll(minute, spot)["execution"]
            self.assertEqual(event["status"], "FILLED")
            self.assertEqual(set(event["legs"]), {"call", "put"})
            self.assertEqual(event["action"], ("ENTRY", "EXIT")[minute])
