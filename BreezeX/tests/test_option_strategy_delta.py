from datetime import timedelta
from decimal import Decimal
import json
from unittest import TestCase
from unittest.mock import patch

from breezex import OptionStrategyEngine, ValidationError
from breezex import trading_calendar as cal
from checks.check_strategy_fno import market


class DeltaTests(TestCase):
    def setUp(self):
        self.bot, self.client, self.prices, _ = self.enterContext(market())
        self.engine = OptionStrategyEngine(risk_free_rate=0.06, dividend_yield=0.01)
        self.plan = self.engine.build_multileg_strategy("Practice", "NIFTY", legs={
            "call": dict(instrument="CE", direction="SHORT", delta=0.30),
            "put": dict(instrument="PE", direction="LONG", strike="DELTA", delta=0.30),
        })
        names = self.plan.get_delta_candidates(self.client)
        self.calls, self.puts = names["call"], names["put"]
        self.deltas = dict(zip(self.calls + self.puts, [.72, .50, .32, -.28, -.50, -.68]))
        self.call = self.plan.remove_leg("put")

    def test_signed_and_unsigned_targets(self):
        with patch.object(self.client._stream.ticks, "cached", side_effect=AssertionError):
            rows = self.plan.resolve_legs(self.client, deltas=self.deltas)
        self.assertEqual(rows["put"]["target_delta"], Decimal("-0.30"))
        self.assertEqual(rows["call"]["delta"], Decimal("0.32"))
        self.assertEqual(rows["call"]["units"], -65)
        self.assertEqual(rows["put"]["strike"], 24950)
        self.assertEqual(self.plan.update_leg("put", delta=-.30), self.plan)

    def test_tie_and_inclusive_tolerance(self):
        deltas = {self.calls[2]: .25, self.calls[0]: .35}
        draft = self.call.update_leg("call", tolerance=.05)
        row = draft.resolve_legs(self.client, deltas=deltas)["call"]
        self.assertEqual(row["strike"], 24950)
        self.assertEqual(row["delta_difference"], Decimal("0.05"))
        with self.assertRaises(ValidationError):
            draft.update_leg("call", tolerance=.049).resolve_legs(self.client, deltas=deltas)

    def test_bad_targets(self):
        for delta in (True, 0, 1, -0.3, "NaN", "Infinity", None, "abc"):
            with self.subTest(delta=delta), self.assertRaises(ValidationError):
                self.call.update_leg("call", delta=delta)
        for changes in (dict(tolerance=-1), dict(steps=2), dict(delta=.3, premium=100),
                        dict(strike="ATM", delta=.3), dict(premium_rule="AT_MOST")):
            with self.assertRaises(ValidationError):
                self.call.update_leg("call", **changes)

    def test_missing_or_invalid_deltas(self):
        for data in ([], {}, {"other": .3}, {self.calls[0]: None}, {self.calls[1]: -.3},
                     {self.calls[0]: 1.2}, {self.calls[0]: float("nan")}):
            with self.assertRaises(ValidationError):
                self.call.resolve_legs(self.client, deltas=data)
        with self.assertRaises(ValidationError):
            self.plan.resolve_legs(self.client, deltas={**self.deltas, self.puts[0]: .28})

    def test_calculated_snapshot(self):
        premiums = dict(zip(self.calls, [130, 102, 75]))
        row = self.call.resolve_legs(self.client, spot_price=25000, premiums=premiums)["call"]
        self.assertEqual(row["delta_source"], "CALCULATED")
        self.assertEqual(row["strike"], 25050)
        reference = self.client.calculate_greeks(25000, 25050, "CE", "2026-12-29",
                                                  option_price=75, risk_free_rate=.06,
                                                  dividend_yield=.01, as_of=cal._now())
        self.assertAlmostEqual(float(row["delta"]), reference["delta"])

    def test_cached_freshness_and_unsolved_iv(self):
        now = cal._now()
        self.prices["NIFTY"] = 25000
        ticks = dict(zip(self.calls, [dict(ltp=1, last_trade_time=now),
                                      dict(ltp=102, last_trade_time=now),
                                      dict(ltp=75, last_trade_time=now-timedelta(seconds=6))]))
        with patch.object(self.client._stream.ticks, "cached", return_value=ticks):
            row = self.call.resolve_legs(self.client)["call"]
            self.assertEqual(row["eligible_count"], 1)
            self.assertEqual(row["strike"], 25000)

    def test_explicit_rate_required_for_inference(self):
        draft = OptionStrategyEngine().build_strategy("A", "NIFTY").add_leg(
            "leg", instrument="CE", direction="LONG", delta=.3)
        with self.assertRaisesRegex(ValidationError, "risk_free_rate"):
            draft.resolve_legs(self.client, spot_price=25000, premiums={self.calls[2]: 75})
        self.assertEqual(draft.resolve_legs(self.client, deltas=self.deltas)["leg"]["strike"], 25050)

    def test_switch_selector_and_round_trip(self):
        draft = self.plan.update_leg("put", tolerance=.01).update_leg("put", premium=100)
        self.assertIsNone(draft.legs[1].tolerance)
        rows = draft.resolve_legs(self.client, deltas=self.deltas, premiums={self.puts[1]: 101})
        self.assertEqual(rows["put"]["premium"], 101)
        data = json.loads(json.dumps(draft.to_dict()))
        self.assertEqual(self.engine.build_multileg_strategy(
            data["name"], data["symbol"], legs=data["legs"], **data["config"]), draft)

    def test_pin_for_automation(self):
        with self.assertRaises(ValidationError):
            self.plan.to_automation_kwargs()
        fixed = self.plan.pin_contracts(self.client, deltas=self.deltas)
        self.bot.set_multileg_execution("trend", self.client, **fixed.to_automation_kwargs())
        rows = self.bot.preview_multileg_contracts("trend", spot_price=24950)
        self.assertEqual(rows["call"]["contract"]["strike"], 25050)
        self.assertEqual(rows["put"]["contract"]["strike"], 24950)
        self.assertFalse(self.client._stream.ticks.paper.orders)

    def test_duplicate_resolution(self):
        plan = self.call.add_leg("second", instrument="CE", direction="LONG", delta=.31)
        with self.assertRaisesRegex(ValidationError, "same contract"):
            plan.resolve_legs(self.client, deltas=self.deltas)
