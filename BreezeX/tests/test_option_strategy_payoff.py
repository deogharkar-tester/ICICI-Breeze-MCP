from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch

from breezex import OptionStrategyEngine, ValidationError
from checks.check_option_strategy_capital import market, spread


class PayoffTests(TestCase):
    def setUp(self):
        _, self.client, _, _ = self.enterContext(market())
        self.plan = spread().pin_contracts(self.client, spot_price=25000)
        self.base = OptionStrategyEngine().build_strategy("test", "NIFTY")

    def prices(self, plan, *prices):
        rows = plan.resolve_legs(self.client)
        return {row["symbol"]: price for row, price in zip(rows.values(), prices, strict=True)}

    def test_spread_and_costs(self):
        prices = self.prices(self.plan, 100, 70)
        self.assertEqual(self.plan.get_max_profit(self.client, premiums=prices), 1300)
        self.assertEqual(self.plan.get_max_loss(self.client, premiums=prices), 1950)
        self.assertEqual(self.plan.get_breakeven(self.client, premiums=prices), [25030])
        report = self.plan.get_expiry_payoff(self.client, premiums=prices, total_costs=65)
        self.assertEqual((report["max_profit"], report["max_loss"], report["breakevens"]),
                         (1235, 2015, [25031]))
        self.assertEqual(report["net_premium"], -1950)

    def test_call_tails(self):
        for direction in ("LONG", "SHORT"):
            plan = self.base.add_leg("call", instrument="CE", direction=direction, strike=25000)
            report = plan.get_expiry_payoff(self.client, premiums=self.prices(plan, 100))
            self.assertEqual(report["breakevens"], [25100])
            upside = direction == "LONG"
            self.assertEqual(report["max_profit"], Decimal("Infinity") if upside else 6500)
            self.assertEqual(report["max_loss"], 6500 if upside else Decimal("Infinity"))

    def test_put_domain_stops_at_zero(self):
        for direction in ("LONG", "SHORT"):
            plan = self.base.add_leg("put", instrument="PE", direction=direction, strike=25000)
            report = plan.get_expiry_payoff(self.client, premiums=self.prices(plan, 100))
            self.assertEqual(report["breakevens"], [24900])
            self.assertEqual(report["max_loss"], 6500 if direction == "LONG" else 24900 * 65)
            self.assertEqual(report["max_profit"], 24900 * 65 if direction == "LONG" else 6500)

    def test_straddle(self):
        plan = self.base.add_leg("put", instrument="PE", direction="LONG", strike=25000)
        plan = plan.add_leg("call", instrument="CE", direction="LONG", strike=25000)
        report = plan.get_expiry_payoff(self.client, premiums=self.prices(plan, 80, 95))
        self.assertEqual(report["breakevens"], [24825, 25175])
        self.assertEqual(report["max_loss"], 175 * 65)
        self.assertEqual(report["tail_slope"], 65)

    def test_ratio_spread(self):
        plan = self.plan.update_leg("upper", lots=2)
        report = plan.get_expiry_payoff(self.client, premiums=self.prices(plan, 100, 40))
        self.assertEqual(report["breakevens"], [25020, 25080])
        self.assertEqual(report["max_profit"], 30 * 65)
        self.assertTrue(report["max_loss"].is_infinite())

    def test_isolated_zero_at_strike(self):
        plan = self.plan.update_leg("upper", lots=2)
        report = plan.get_expiry_payoff(self.client, premiums=self.prices(plan, 100, 25))
        self.assertEqual(report["breakevens"], [25050])
        self.assertEqual(report["max_profit"], 0)

    def test_zero_intervals(self):
        self.assertEqual(self.plan.get_breakeven(self.client, premiums=self.prices(self.plan, 70, 70)),
                         [(0, 25000)])
        self.assertEqual(self.plan.get_breakeven(self.client, premiums=self.prices(self.plan, 120, 70)),
                         [(25050, Decimal("Infinity"))])

    def test_no_root(self):
        report = self.plan.get_expiry_payoff(self.client, premiums=self.prices(self.plan, 100, 70),
                                             total_costs=1301)
        self.assertEqual(report["breakevens"], [])
        self.assertEqual(report["best_pnl"], -1)
        self.assertEqual(report["max_profit"], 0)

    def test_invalid_inputs(self):
        mixed = self.plan.update_leg("upper", expiry=1, strike=25000)
        with self.assertRaisesRegex(ValidationError, "same date"):
            mixed.get_expiry_payoff(self.client, premiums=self.prices(mixed, 80, 105))
        for cost in (-1, True, "NaN", "0.001"):
            with self.assertRaises(ValidationError):
                self.plan.get_expiry_payoff(self.client, premiums=self.prices(self.plan, 100, 70),
                                            total_costs=cost)
        for prices in ({}, self.prices(self.plan, 100, "70.01")):
            with self.assertRaises(ValidationError):
                self.plan.get_expiry_payoff(self.client, premiums=prices)

    def test_cached_snapshot_and_no_orders(self):
        prices = self.prices(self.plan, 100, 70)
        from breezex import trading_calendar as cal
        ticks = {name: dict(ltp=price, last_trade_time=cal._now()) for name, price in prices.items()}
        with patch.object(self.client._stream.ticks, "cached", return_value=ticks) as read:
            report = self.plan.get_expiry_payoff(self.client)
            self.assertEqual(read.call_count, 1)
        self.assertEqual(report["breakevens"], [25030])
        self.assertFalse(self.client._stream.ticks.paper.orders)
