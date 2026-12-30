from datetime import timedelta
from decimal import Decimal
import json
from unittest import TestCase
from unittest.mock import patch

from breezex import OptionStrategyEngine, ValidationError
from breezex import trading_calendar as cal
from checks.check_strategy_fno import market


class PremiumTests(TestCase):
    def setUp(self):
        self.bot, self.client, _, _ = self.enterContext(market())
        self.engine = OptionStrategyEngine(max_age_seconds=3)
        self.draft = self.engine.build_strategy("Practice", "NIFTY").add_leg(
            "call", instrument="CE", direction="LONG", premium="100")
        self.names = self.draft.get_premium_candidates(self.client)["call"]
        self.prices = dict(zip(self.names, [130, 102, 95], strict=True))

    def select(self, **changes):
        draft = self.draft.update_leg("call", **changes)
        return draft.resolve_legs(self.client, premiums=self.prices)["call"]

    def test_directions_and_exact_tolerance(self):
        self.assertEqual(self.select()["strike"], 25000)
        self.assertEqual(self.select(premium_rule="at_most", tolerance=5)["premium"], 95)
        self.assertEqual(self.select(premium_rule="AT_LEAST")["premium_difference"], 2)
        self.assertEqual(self.select(premium=95, tolerance=0)["eligible_count"], 1)
        with self.assertRaises(ValidationError):
            self.select(premium_rule="AT_MOST", tolerance="4.99")
        with self.assertRaises(ValidationError):
            self.select(premium=140, premium_rule="AT_LEAST")
        self.client.get_cached_tick.assert_not_called()

    def test_decimal_tie(self):
        self.prices = {self.names[2]: "99.95", self.names[0]: "100.05"}
        row = self.select()
        self.assertEqual(row["strike"], 24950)
        self.assertEqual(row["premium_difference"], Decimal("0.05"))

    def test_side_and_expiry(self):
        draft = self.draft.add_leg("put", instrument="PE", direction="SHORT", premium=100)
        draft = draft.add_leg("next", instrument="CE", direction="LONG", expiry=1, premium=100)
        names = draft.get_premium_candidates(self.client)
        prices = {**self.prices, names["put"][1]: 99, names["next"][0]: 101}
        rows = draft.resolve_legs(self.client, premiums=prices)
        self.assertEqual([r["premium"] for r in rows.values()], [102, 99, 101])
        self.assertEqual(rows["next"]["units"], 50)
        self.assertEqual(rows["put"]["units"], -65)

    def test_cache_batch_filters_stale_future_and_missing(self):
        now = cal._now()
        ticks = {n: dict(ltp=p, last_trade_time=now-timedelta(seconds=age))
                 for n, p, age in zip(self.names, [100, 99, 95], [4, -1, 3])}
        with patch.object(self.client._stream.ticks, "cached", return_value=ticks) as cached:
            row = self.draft.resolve_legs(self.client)["call"]
            self.assertEqual(row["premium"], 95)
            cached.assert_called_once_with(sorted(self.names), 3)
            ticks[self.names[2]] = None
            with self.assertRaises(ValidationError):
                self.draft.resolve_legs(self.client)

    def test_explicit_prices_do_not_fall_back(self):
        with patch.object(self.client._stream.ticks, "cached", side_effect=AssertionError):
            for prices in ({}, {"NIFTY": 200}, [], {self.names[0]: 0}, {self.names[1]: "NaN"}):
                with self.assertRaises(ValidationError):
                    self.draft.resolve_legs(self.client, premiums=prices)

    def test_pin_mixed_basket_and_export(self):
        draft = self.draft.add_leg("hedge", instrument="PE", direction="SHORT", strike="ATM")
        with self.assertRaises(ValidationError):
            draft.to_automation_kwargs()
        fixed = draft.pin_contracts(self.client, spot_price=25000, premiums=self.prices)
        self.bot.set_multileg_execution("trend", self.client, **fixed.to_automation_kwargs())
        self.assertEqual(fixed.resolve_legs(self.client)["call"]["strike"], 25000)
        self.assertEqual(draft.legs[0].strike, "PREMIUM")
        self.assertNotIn("premium", fixed.get_legs()["call"])
        self.assertFalse(self.client._stream.ticks.paper.orders)

    def test_same_contract_rejected(self):
        draft = self.draft.add_leg("other", instrument="CE", direction="SHORT", premium=101)
        with self.assertRaises(ValidationError):
            draft.resolve_legs(self.client, premiums=self.prices)

    def test_edit_and_json(self):
        fixed = self.draft.update_leg("call", strike=25000)
        draft = fixed.update_leg("call", premium=101, tolerance="0.5")
        draft = draft.add_leg("put", instrument="PE", direction="SHORT", strike="ATM")
        data = json.loads(json.dumps(draft.to_dict()))
        self.assertEqual(self.engine.build_multileg_strategy(
            data["name"], data["symbol"], legs=data["legs"], **data["config"]), draft)

    def test_invalid_settings(self):
        for changes in (dict(premium=0), dict(premium=True), dict(premium="Inf"),
                        dict(premium_rule="BUY"), dict(tolerance=-1), dict(steps=2),
                        dict(strike="ATM", premium=100), dict(premium=None)):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                self.draft.update_leg("call", **changes)
