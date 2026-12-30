from dataclasses import FrozenInstanceError
from datetime import date
from decimal import Decimal
import json
from unittest import TestCase
from unittest.mock import patch

from breezex import OptionLeg, OptionStrategy, OptionStrategyEngine, ValidationError
from checks.check_strategy_fno import market


class OptionBuilderTests(TestCase):
    def setUp(self):
        self.engine = OptionStrategyEngine(lots=2, expiry=1)
        self.terms = {
            "lower": dict(instrument="call", direction="long"),
            "upper": dict(instrument="CE", direction="SHORT", strike="otm", lots=1),
        }

    def build(self, **kwargs):
        return self.engine.build_multileg_strategy("Trend", "nifty", legs=self.terms, **kwargs)

    def test_offline_and_defaults(self):
        with (patch("socket.socket.connect", side_effect=AssertionError),
              patch("breezex.config.resolve", side_effect=AssertionError)):
            spread = self.build(lots=3)
        self.assertEqual(spread.legs[0], OptionLeg("lower", "CE", "LONG", lots=3, expiry=1))
        self.assertEqual(spread.legs[1].lots, 1)
        self.assertEqual(self.engine.get_strategy_config()["lots"], 2)
        self.assertEqual(list(spread.get_legs()), ["lower", "upper"])

    def test_incremental_and_atomic_edits(self):
        draft = self.engine.build_strategy("Trend", "NIFTY")
        single = draft.add_leg("lower", **self.terms["lower"])
        both = single.add_leg("upper", **self.terms["upper"])
        self.assertEqual(both, self.build())
        self.assertEqual(both.remove_leg("UPPER"), single)
        self.assertEqual(single.remove_leg("lower"), draft)
        revised = both.update_leg("Upper", steps=2)
        self.assertEqual(revised.legs[1].steps, 2)
        self.assertEqual(both.legs[1].steps, 1)
        with self.assertRaises(ValidationError):
            both.update_leg("upper", strike="ATM")
        with self.assertRaises(ValidationError):
            single.to_automation_kwargs()
        with self.assertRaises(ValidationError):
            draft.remove_leg("missing")

    def test_fixed_strikes_and_json(self):
        spread = self.build(expiry=date(2027, 1, 5)).update_leg("lower", strike=Decimal("25000.05"))
        data = json.loads(json.dumps(spread.to_dict()))
        self.assertEqual(data["legs"]["lower"]["strike"], "25000.05")
        self.assertEqual(data["legs"]["upper"]["expiry"], "2027-01-05")
        self.assertEqual(self.engine.build_multileg_strategy(
            data["name"], data["symbol"], legs=data["legs"], **data["config"]), spread)

    def test_snapshot_isolation(self):
        draft = self.build()
        self.terms["upper"]["lots"] = 10
        draft.get_legs()["upper"]["lots"] = 12
        draft.to_automation_kwargs()["legs"]["upper"]["lots"] = 20
        self.assertEqual(draft.legs[1].lots, 1)
        with self.assertRaises(FrozenInstanceError):
            draft.legs[1].lots = 9
        with self.assertRaises(ValidationError):
            OptionStrategy("A", "NIFTY", legs=list(draft.legs))

    def test_invalid_legs(self):
        for changes in (dict(instrument="FUT"), dict(direction="BUY"), dict(steps=2),
                        dict(lots=True), dict(lots=None), dict(expiry=-1), dict(strike=None),
                        dict(strike=0), dict(strike="NaN"), dict(unknown=True)):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                self.build().update_leg("lower", **changes)
        for legs in ({}, {"one": self.terms["lower"]}, {"a": {}, "b": {}}, None):
            with self.assertRaises(ValidationError):
                self.engine.build_multileg_strategy("Trend", "NIFTY", legs=legs)

    def test_duplicate_contracts_and_names(self):
        draft = self.build().update_leg("lower", strike=25000)
        for label, strike in (("LOWER", 25100), ("third", "25000.00"), ("bad name", 24000)):
            with self.assertRaises(ValidationError):
                draft.add_leg(label, instrument="CALL", direction="SHORT", strike=strike)

    def test_mixed_expiry(self):
        calendar = self.build().update_leg("upper", expiry=0, strike="ATM")
        self.assertEqual([leg.expiry for leg in calendar.legs], [1, 0])
        with self.assertRaises(ValidationError):
            calendar.to_automation_kwargs()

    def test_four_legs(self):
        basket = self.build().add_leg("put", instrument="PE", direction="SHORT")
        basket = basket.add_leg("hedge", instrument="PUT", direction="LONG", strike="OTM")
        self.assertEqual(len(basket.to_automation_kwargs()["legs"]), 4)

    def test_paper_contract_preview(self):
        with market() as (bot, client, prices, poll):
            draft = self.build(expiry=0)
            bot.set_multileg_execution("trend", client, **draft.to_automation_kwargs())
            legs = bot.preview_multileg_contracts("trend", spot_price=25000)
            self.assertEqual(legs["lower"]["units"], 130)
            self.assertEqual(legs["upper"]["units"], -65)
            self.assertEqual(legs["upper"]["contract"]["strike"], 25050)
            self.assertFalse(client._stream.ticks.paper.orders)
