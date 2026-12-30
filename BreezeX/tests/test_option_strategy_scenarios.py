from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch

from breezex import OptionStrategyEngine, ValidationError
from checks.check_option_strategy_calendar_spread import expiries
from checks.check_option_strategy_custom import butterflies
from checks.check_option_strategy_monitor import market, ticks
from checks.check_option_strategy_stock import stock_options


class ScenarioTests(TestCase):
    def setUp(self):
        _, self.client, self.prices, _ = self.enterContext(market())
        self.engine = OptionStrategyEngine(risk_free_rate=.06)
        self.plan = self.engine.straddle("NIFTY", strike=25000)
        self.premiums = {r["symbol"]: 100 for r in self.plan.resolve_legs(self.client).values()}

    def test_expiry_exact_intrinsic_and_costs(self):
        for direction, sign in (("LONG", 1), ("SHORT", -1)):
            plan = OptionStrategyEngine().straddle("NIFTY", strike=25000, direction=direction)
            result = plan.simulate_expiry(self.client, [0, 24800, 25000, 25300],
                                          premiums=self.premiums, total_costs=65)
            self.assertEqual(result.pnl.tolist(), [sign*x-65 for x in (24800*65, 0, -13000, 6500)])
            self.assertEqual(result.iloc[2].leg_prices, {"call": 0, "put": 0})
            self.assertEqual(result.attrs["first_expiry"], result.iloc[0].valuation_time)

    def test_grid_and_shift_direction(self):
        grid = self.plan.scenario_analysis(self.client, [24950, 25000, 25050], premiums=self.premiums,
                                           days_forward=[0, 1], iv_shifts=[0, .02], iv=.20)
        self.assertEqual(len(grid), 12)
        self.assertGreater(grid.pnl.iloc[4], grid.pnl.iloc[1])
        self.assertLess(grid.pnl.iloc[7], grid.pnl.iloc[1])
        self.assertEqual(grid.pnl.iloc[1], Decimal("2048.73"))

    def test_inference_uses_one_spot_and_one_price_batch(self):
        self.prices["NIFTY"] = 25000
        plan = self.engine.straddle("NIFTY")
        data = ticks(self.premiums, (100, 100))
        with patch.object(self.client._stream.ticks, "cached", return_value=data) as cached:
            grid = plan.scenario_analysis(self.client, [24700, 25000, 25300], iv_shifts=[0, .01])
        self.client.get_cached_tick.assert_called_once()
        cached.assert_called_once()
        self.assertEqual(grid.pnl.iloc[1], 0)
        self.assertEqual({r["strike"] for r in grid.attrs["legs"].values()}, {25000})

    def test_put_call_parity(self):
        from math import exp
        plan = self.engine.synthetic_futures("NIFTY", strike=25000, dividend_yield=.02)
        grid = plan.scenario_analysis(self.client, [0, 24700, 25200], premiums=self.premiums, iv=.3)
        years = (grid.attrs["first_expiry"]-grid.attrs["as_of"]).total_seconds()/(365*86400)
        for row in grid.itertuples():
            expected = 65*(float(row.spot)*exp(-.02*years) - 25000*exp(-.06*years))
            self.assertAlmostEqual(float(row.pnl), expected, places=2)

    def test_custom_expiry_agrees_with_payoff(self):
        plan = butterflies()
        prices = {r["symbol"]: p for r, p in zip(plan.resolve_legs(self.client).values(),
                                                  (110, 70, 40, 40, 70, 110), strict=True)}
        points = plan.get_expiry_payoff(self.client, premiums=prices, total_costs=75)["payoff_points"]
        grid = plan.simulate_expiry(self.client, [p["spot"] for p in points], premiums=prices, total_costs=75)
        self.assertEqual(grid.pnl.tolist(), [p["pnl"] for p in points])

    def test_later_option_retains_time_value(self):
        with market(download=expiries) as (_, client, _, _):
            plan = self.engine.calendar_spread("NIFTY", strike=25000)
            rows = plan.resolve_legs(client)
            prices = {rows["near"]["symbol"]: 70, rows["far"]["symbol"]: 100}
            iv = {rows["far"]["symbol"]: .2}
            grid = plan.simulate_expiry(client, 25000, premiums=prices, iv=iv)
            marks = grid.iloc[0].leg_prices
            self.assertEqual(marks["near"], 0)
            self.assertGreater(marks["far"], 0)
            self.assertEqual(grid.pnl.iloc[0], ((marks["far"] - 30)*65).quantize(Decimal(".01")))

    def test_stock_and_put(self):
        with market(download=stock_options) as (_, client, _, _):
            plan = self.engine.protective_put("RELIANCE", stock_entry=1200, strike=1150)
            prices = {plan.resolve_legs(client)["long_put"]["symbol"]: 20}
            result = plan.simulate_expiry(client, [0, 1100, 1300], premiums=prices)
            self.assertEqual(result.pnl.tolist(), [-35000, -35000, 40000])

    def test_invalid_scenarios(self):
        for changes in (dict(spot_prices=[]), dict(spot_prices=-1), dict(days_forward=-1),
                        dict(days_forward=2), dict(iv_shifts=-.2), dict(iv_shifts=[]),
                        dict(iv={}), dict(total_costs=-1), dict(premiums={})):
            inputs = dict(spot_prices=25000, premiums=self.premiums, iv=.2)
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                self.plan.scenario_analysis(self.client, **{**inputs, **changes})
        with self.assertRaises(ValidationError):
            OptionStrategyEngine().straddle("NIFTY", strike=25000).scenario_analysis(
                self.client, 25000, iv=.2, premiums=self.premiums)
