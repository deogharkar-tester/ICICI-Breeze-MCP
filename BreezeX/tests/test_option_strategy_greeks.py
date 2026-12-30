from unittest import TestCase
from unittest.mock import patch

from breezex import MarketDataUnavailableError, OptionStrategyEngine, ValidationError, greeks
from breezex import trading_calendar as cal
from checks.check_option_strategy_calendar_spread import expiries
from checks.check_option_strategy_custom import butterflies
from checks.check_option_strategy_stock import stock_options
from checks.check_strategy_fno import market


class StrategyGreeksTests(TestCase):
    def setUp(self):
        _, self.client, self.prices, _ = self.enterContext(market())
        self.engine = OptionStrategyEngine(risk_free_rate=0.06)
        self.plan = self.engine.straddle("NIFTY", strike=25000)
        self.rows = self.plan.resolve_legs(self.client)
        self.prices_by_symbol = {row["symbol"]: 100 for row in self.rows.values()}

    def test_signed_units_and_iv_mapping(self):
        plan = self.engine.ratio_spread("NIFTY", strike=25000, lots=2)
        rows = plan.resolve_legs(self.client)
        ivs = {rows["long_call"]["symbol"]: .20, rows["short_call"]["symbol"]: .23}
        report = plan.get_strategy_greeks(self.client, spot_price=25000, iv=ivs, dividend_yield=.01)
        for name, units in (("long_call", 130), ("short_call", -260)):
            row = rows[name]
            expected = self.client.calculate_greeks(25000, float(row["strike"]), "CE", row["expiry"],
                    risk_free_rate=.06, dividend_yield=.01, iv=ivs[row["symbol"]], as_of=report["as_of"])
            for key in greeks.NAMES:
                self.assertEqual(report["legs"][name]["per_unit"][key], expected[key])
                self.assertAlmostEqual(report["legs"][name][key], units * expected[key])
        for key in greeks.NAMES:
            self.assertAlmostEqual(report[key], sum(leg[key] for leg in report["legs"].values()))
        self.assertEqual(plan.config.dividend_yield, 0)

    def test_synthetic_parity(self):
        for direction, units in (("LONG", 65), ("SHORT", -65)):
            plan = self.engine.synthetic_futures("NIFTY", direction=direction)
            report = plan.get_strategy_greeks(self.client, spot_price=25000, iv=.2)
            self.assertAlmostEqual(report["delta"], units)
            self.assertEqual((report["gamma"], report["vega"]), (0, 0))

    def test_calendar_uses_each_expiry(self):
        with market(download=expiries) as (_, client, _, _):
            plan = self.engine.calendar_spread("NIFTY")
            result = plan.get_strategy_greeks(client, spot_price=25000, iv=.2)
            self.assertGreater(result["vega"], 0)
            self.assertLess(result["gamma"], 0)

    def test_existing_stock(self):
        with market(download=stock_options) as (_, client, _, _):
            for build in (self.engine.covered_call, self.engine.protective_put):
                plan = build("RELIANCE", stock_entry=1200, shares=500)
                result = plan.get_strategy_greeks(client, spot_price=1200, iv=.25)
                stock, option = result["legs"].values()
                self.assertEqual(stock["delta"], 500)
                self.assertAlmostEqual(result["delta"], 500 + option["delta"])
                for key in ("gamma", "theta", "vega", "rho"):
                    self.assertEqual(result[key], option[key])

    def test_premium_inversion_and_cached_prices(self):
        expected = self.plan.get_strategy_greeks(self.client, spot_price=25000, premiums=self.prices_by_symbol)
        self.prices["NIFTY"] = 25000
        ticks = {sym: dict(ltp=price, last_trade_time=cal._now()) for sym, price in self.prices_by_symbol.items()}
        with patch.object(self.client._stream.ticks, "cached", return_value=ticks) as cached:
            actual = self.plan.get_strategy_greeks(self.client)
            cached.assert_called_once()
        self.assertEqual(actual, expected)
        self.assertTrue(all(row["iv"] > 0 for row in actual["legs"].values()))
        self.client.get_cached_tick.assert_called_once()

    def test_delta_selector_and_supplied_iv(self):
        plan = self.engine.custom_strategy("NIFTY", legs=[dict(instrument="CE", direction="SHORT", delta=.5)])
        with patch.object(self.client._stream.ticks, "cached", side_effect=AssertionError):
            report = plan.get_strategy_greeks(self.client, spot_price=25000, iv=.2)
        leg = report["legs"]["leg_1"]
        self.assertAlmostEqual(report["delta"], -65 * float(leg["selection_delta"]))
        self.assertEqual(leg["strike"], 25000)

    def test_custom_plan_rate_override(self):
        plan = butterflies()
        report = plan.get_strategy_greeks(self.client, spot_price=25000, iv=.2, risk_free_rate=0)
        self.assertEqual(len(report["legs"]), 6)
        self.assertIsNone(plan.config.risk_free_rate)
        with self.assertRaises(ValidationError):
            plan.get_strategy_greeks(self.client, spot_price=25000, iv=.2)

    def test_fail_closed(self):
        for inputs in (dict(iv=True), dict(iv=-.1), dict(iv={}), dict(premiums={}),
                       dict(iv=.2, premiums=self.prices_by_symbol), dict(iv=.2, risk_free_rate=False)):
            with self.subTest(inputs=inputs), self.assertRaises(ValidationError):
                self.plan.get_strategy_greeks(self.client, spot_price=25000, **inputs)
        with self.assertRaises(MarketDataUnavailableError):
            self.plan.get_strategy_greeks(self.client, spot_price=25000,
                                         premiums={s: 30000 for s in self.prices_by_symbol})
        with self.assertRaises(ValidationError):
            self.plan.get_strategy_greeks(self.client, iv=.2)
