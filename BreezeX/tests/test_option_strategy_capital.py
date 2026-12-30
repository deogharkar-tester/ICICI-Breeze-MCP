from datetime import timedelta
from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch

from breezex import ValidationError, trading_calendar as cal
from checks.check_option_strategy_capital import market, spread


class CapitalTests(TestCase):
    def setUp(self):
        _, self.client, _, _ = self.enterContext(market())
        self.plan = spread().pin_contracts(self.client, spot_price=25000)
        rows = self.plan.resolve_legs(self.client)
        self.buy, self.sell = (row["symbol"] for row in rows.values())
        self.prices = {self.buy: 100, self.sell: 70}
        self.args = dict(premiums=self.prices, margin_per_lot={"upper": 12000})

    def test_spread_and_budget(self):
        with patch.object(self.client, "_call", side_effect=AssertionError):
            report = self.plan.estimate_capital(self.client, **self.args, buffer_percent=10,
                                                available_capital=20000)
        self.assertEqual(report["premium_paid"], 6500)
        self.assertEqual(report["premium_received"], 4550)
        self.assertEqual(report["net_premium"], -1950)
        self.assertEqual(report["legs"]["upper"]["capital_required"], 12000)
        self.assertEqual(report["capital_required"], 20350)
        self.assertEqual(report["shortfall"], 350)
        self.assertFalse(report["sufficient"])
        self.assertEqual(report["remaining_capital"], -350)
        self.assertEqual(self.plan.get_margin(self.client, **self.args), 18500)

    def test_long_only_buffer_rounded_up(self):
        plan = self.plan.remove_leg("upper")
        report = plan.estimate_capital(self.client, premiums={self.buy: "0.05"},
                                       buffer_percent=1, available_capital="3.29")
        self.assertEqual(report["buffer_amount"], Decimal("0.04"))
        self.assertTrue(report["sufficient"])
        self.assertEqual(report["remaining_capital"], 0)
        self.assertEqual(report["margin_source"], "NONE")

    def test_credit_does_not_reduce_margin(self):
        plan = self.plan.remove_leg("lower").update_leg("upper", lots=2)
        report = plan.estimate_capital(self.client, **self.args)
        self.assertEqual(report["net_premium"], 9100)
        self.assertEqual(report["capital_required"], 24000)
        self.assertIsNone(report["sufficient"])
        self.assertIsNone(report["shortfall"])

    def test_broker_read_is_explicit_and_uses_total_quantity(self):
        plan = self.plan.update_leg("upper", lots=2)
        data = dict(span_margin_required="19000", non_span_margin_required="900.25")
        with patch.object(self.client, "_call", return_value={"data": data}) as read:
            report = plan.estimate_capital(self.client, premiums=self.prices, use_broker=True)
        self.assertEqual(read.call_count, 1)
        self.assertEqual(read.call_args.args[1], "margincalculator")
        order, = read.call_args.kwargs["list_of_positions"]
        self.assertEqual((order["quantity"], order["action"]), ("130", "sell"))
        self.assertEqual(report["base_capital"], Decimal("26400.25"))
        self.assertEqual(self.client.get_trading_mode(), "PAPER")
        self.assertFalse(self.client._stream.ticks.paper.orders)

    def test_invalid_inputs_before_requests(self):
        with patch.object(self.client, "_call", side_effect=AssertionError):
            for changes in (dict(margin_per_lot=None), dict(margin_per_lot={"lower": 100}),
                            dict(margin_per_lot={"upper": 0}), dict(use_broker=True),
                            dict(use_broker=1), dict(buffer_percent=-1), dict(available_capital=True),
                            dict(available_capital="0.001"), dict(available_capital="NaN"),
                            dict(premiums={self.buy: 100}), dict(premiums={self.buy: 3.01, self.sell: 70})):
                with self.subTest(changes=changes), self.assertRaises(ValidationError):
                    self.plan.estimate_capital(self.client, **(self.args | changes))

    def test_cached_prices_one_batch_and_stale_rejection(self):
        ticks = {name: dict(ltp=value, last_trade_time=cal._now()) for name, value in self.prices.items()}
        with patch.object(self.client._stream.ticks, "cached", return_value=ticks) as cached:
            result = self.plan.estimate_capital(self.client, margin_per_lot={"upper": 12000})
            self.assertEqual(result["base_capital"], 18500)
            self.assertEqual(cached.call_count, 1)
            ticks[self.sell]["last_trade_time"] -= timedelta(seconds=6)
            with self.assertRaises(ValidationError):
                self.plan.estimate_capital(self.client, margin_per_lot={"upper": 12000})

    def test_mixed_expiries_and_lots(self):
        plan = self.plan.update_leg("upper", expiry=1, strike=25000, lots=3)
        later = plan.resolve_legs(self.client)["upper"]["symbol"]
        report = plan.estimate_capital(self.client, premiums={self.buy: 100, later: 80},
                                       margin_per_lot={"upper": 5000})
        self.assertEqual(report["legs"]["upper"]["units"], -150)
        self.assertEqual(report["premium_received"], 12000)
        self.assertEqual(report["capital_required"], 21500)

    def test_dynamic_selection_uses_selected_premiums(self):
        plan = self.plan.update_leg("lower", premium=99).update_leg("upper", delta=.3)
        report = plan.estimate_capital(self.client, **self.args, deltas={self.sell: .32})
        self.assertEqual(report["premium_paid"], 6500)
        self.assertEqual(report["legs"]["upper"]["premium"], 70)
        self.assertEqual(report["base_capital"], 18500)
