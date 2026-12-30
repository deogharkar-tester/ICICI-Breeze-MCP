from unittest import TestCase

from breezex import BreezeX, OptionStrategyEngine, ValidationError
from checks.check_option_strategy_calendar_spread import expiries, market


class CalendarSpreadTests(TestCase):
    def setUp(self):
        self.engine = OptionStrategyEngine()
        _, self.client, _, _ = self.enterContext(market(download=expiries))

    def test_common_atm_and_pinning(self):
        plan = self.engine.calendar_spread(" nifty ", lots=2)
        self.assertEqual(plan, BreezeX.calendar_spread("NIFTY", lots=2))
        fixed = plan.pin_contracts(self.client, spot_price=25050)
        self.assertEqual(fixed.to_dict()["strategy_type"], "CALENDAR")
        rows = fixed.resolve_legs(self.client)
        self.assertEqual([(r["expiry"], r["strike"], r["units"]) for r in rows.values()],
                         [("2026-12-29", 25000, -130), ("2027-01-05", 25000, 130)])

    def test_diagonal_in_expiry_order(self):
        plan = self.engine.calendar_spread("NIFTY", instrument="put", direction="short",
                                           near_expiry="CURRENT_WEEK", far_expiry="NEXT_WEEK",
                                           strikes=[25000, 24950])
        self.assertEqual(plan.strategy_type, "DIAGONAL")
        rows = plan.resolve_legs(self.client)
        self.assertEqual([(r["strike"], r["units"]) for r in rows.values()], [(25000, 65), (24950, -65)])
        self.client.get_cached_tick.assert_not_called()

    def test_invalid_inputs(self):
        for args in (dict(near_expiry=1), dict(near_expiry=2, far_expiry=0),
                     dict(near_expiry="2027-01-05", far_expiry="2026-12-29"),
                     dict(direction="BUY"), dict(instrument="FUT"), dict(strikes=[25000]),
                     dict(strikes=[25000, 24950], strike=25000), dict(near_expiry=0, expiry=1)):
            with self.subTest(args=args), self.assertRaises(ValidationError):
                self.engine.calendar_spread("NIFTY", **args)

    def test_resolved_dates_and_lots(self):
        for args in (dict(far_expiry="CURRENT_WEEK"), dict(near_expiry="NEXT_WEEK", far_expiry=0)):
            with self.assertRaisesRegex(ValidationError, "far expiry"):
                self.engine.calendar_spread("NIFTY", **args).resolve_legs(self.client, spot_price=25000)
        with market() as (_, client, _, _), self.assertRaisesRegex(ValidationError, "lot sizes"):
            self.engine.calendar_spread("NIFTY", strike=25000).resolve_legs(client)

    def test_invalid_edits(self):
        plan = self.engine.calendar_spread("NIFTY", strike=25000)
        for changes in (dict(strike=24950), dict(lots=2), dict(instrument="PE"),
                        dict(direction="SHORT"), dict(expiry=0)):
            with self.assertRaises(ValidationError):
                plan.update_leg("far", **changes)

    def test_scenarios(self):
        for side, settlement in (("CE", 25010), ("PE", 24990)):
            for direction, expected in (("LONG", 260), ("SHORT", -390)):
                plan = self.engine.calendar_spread("NIFTY", instrument=side, direction=direction, strike=25000)
                rows = plan.resolve_legs(self.client)
                prices = {rows["near"]["symbol"]: 70, rows["far"]["symbol"]: 100}
                self.assertEqual(plan.get_near_expiry_pnl(self.client, premiums=prices, settlement=settlement,
                                                         far_price=45, total_costs=65), expected)

    def test_single_expiry_guards_and_margin(self):
        plan = self.engine.calendar_spread("NIFTY", strike=25000)
        rows = plan.resolve_legs(self.client)
        prices = {rows["near"]["symbol"]: 70, rows["far"]["symbol"]: 100}
        self.assertEqual(plan.get_margin(self.client, premiums=prices, margin_per_lot={"near": 12000}), 18500)
        with self.assertRaisesRegex(ValidationError, "same date"):
            plan.get_expiry_payoff(self.client, premiums=prices)
        with self.assertRaisesRegex(ValidationError, "shared expiry"):
            plan.to_automation_kwargs()
