from decimal import Decimal
from math import log, sqrt
from statistics import NormalDist
from unittest import TestCase
from unittest.mock import patch

from breezex import OptionStrategyEngine, ValidationError
from breezex import trading_calendar as cal
from checks.check_option_strategy_calendar_spread import expiries
from checks.check_option_strategy_stock import stock_options
from checks.check_strategy_fno import market


class ProbabilityTests(TestCase):
    def setUp(self):
        _, self.client, self.prices, _ = self.enterContext(market())
        self.engine = OptionStrategyEngine(risk_free_rate=.06)
        self.plan = self.engine.straddle("NIFTY", strike=25000)
        rows = self.plan.resolve_legs(self.client)
        self.premiums = {row["symbol"]: 100 for row in rows.values()}
        self.inputs = dict(iv=.2, spot_price=25000, premiums=self.premiums)

    def test_straddle_tails_and_center(self):
        long = self.plan.get_probability_of_profit(self.client, **self.inputs)
        short = self.engine.straddle("NIFTY", direction="SHORT").get_probability_of_profit(
            self.client, **self.inputs)
        self.assertEqual(long["profit_ranges"], [(0, 24800), (25200, Decimal("Infinity"))])
        self.assertEqual(short["profit_ranges"], [(24800, 25200)])
        years = (long["expiry_time"] - long["as_of"]).total_seconds() / (365 * 86400)
        dist = NormalDist(.04 * years, .2 * sqrt(years))
        expected = dist.cdf(log(25200 / 25000)) - dist.cdf(log(24800 / 25000))
        self.assertAlmostEqual(short["pop_percent"], 100 * expected)
        self.assertAlmostEqual(long["probability_of_profit"], 1 - expected)
        self.assertEqual(long["probability_of_breakeven"], 0)

    def test_costs_reduce_probability(self):
        before = self.plan.get_probability_of_profit(self.client, **self.inputs)
        after = self.plan.get_probability_of_profit(self.client, total_costs=65, **self.inputs)
        self.assertLess(after["pop_percent"], before["pop_percent"])
        self.assertEqual(after["breakevens"], [24799, 25201])

    def test_half_probability_at_median(self):
        plan = self.engine.synthetic_futures("NIFTY")
        result = plan.get_probability_of_profit(self.client, **self.inputs, dividend_yield=.04)
        self.assertAlmostEqual(result["probability_of_profit"], .5)
        self.assertEqual(plan.config.dividend_yield, 0)

    def test_flat_and_no_profit(self):
        spread = self.engine.vertical_spread(
            "NIFTY", strikes=[25000, 25050])
        rows = spread.resolve_legs(self.client)
        inputs = dict(spot_price=25000, iv=.2, premiums={rows["long_call"]["symbol"]: 100,
                                                      rows["short_call"]["symbol"]: 50})
        report = spread.get_probability_of_profit(self.client, **inputs)
        self.assertEqual(report["profit_ranges"], [])
        self.assertEqual(report["pop_percent"], 0)
        self.assertGreater(report["probability_of_breakeven"], 0)
        self.assertAlmostEqual(report["probability_of_loss"] + report["probability_of_breakeven"], 1)
        loss = spread.get_probability_of_profit(self.client, total_costs=1, **inputs)
        self.assertEqual(loss["probability_of_loss"], 1)

    def test_stock_and_guaranteed_positive_synthetic_example(self):
        with market(download=stock_options) as (_, client, _, _):
            for entry, expected in ((1100, 100), (1200, None)):
                plan = self.engine.protective_put("RELIANCE", stock_entry=entry, strike=1150)
                symbol = plan.resolve_legs(client)["long_put"]["symbol"]
                result = plan.get_probability_of_profit(client, iv=.2, spot_price=1200, premiums={symbol: 20})
                if expected:
                    self.assertEqual(result["pop_percent"], expected)
                else:
                    self.assertEqual(result["profit_ranges"], [(1220, Decimal("Infinity"))])

    def test_cached_inputs(self):
        self.prices["NIFTY"] = 25000
        ticks = {s: dict(ltp=p, last_trade_time=cal._now()) for s, p in self.premiums.items()}
        with patch.object(self.client._stream.ticks, "cached", return_value=ticks) as cached:
            report = self.plan.get_probability_of_profit(self.client, iv=.2)
            cached.assert_called_once()
        self.assertEqual(report, self.plan.get_probability_of_profit(self.client, **self.inputs))

    def test_invalid_inputs_and_dates(self):
        for changes in (dict(iv=0), dict(iv=True), dict(iv=float("nan")), dict(premiums={}),
                        dict(spot_price=-1), dict(total_costs=-1), dict(as_of="2026-12-30")):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                self.plan.get_probability_of_profit(self.client, **{**self.inputs, **changes})
        with self.assertRaises(ValidationError):
            OptionStrategyEngine().straddle("NIFTY").get_probability_of_profit(self.client, **self.inputs)

    def test_mixed_expiries_rejected(self):
        with market(download=expiries) as (_, client, _, _):
            plan = self.engine.calendar_spread("NIFTY", strike=25000)
            prices = {r["symbol"]: 100 for r in plan.resolve_legs(client).values()}
            with self.assertRaisesRegex(ValidationError, "same date"):
                plan.get_probability_of_profit(client, iv=.2, spot_price=25000, premiums=prices)
