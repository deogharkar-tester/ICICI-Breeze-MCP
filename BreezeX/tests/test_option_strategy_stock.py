import json
from decimal import Decimal
from unittest import TestCase

from breezex import BreezeX, OptionStrategyEngine, ValidationError
from checks.check_option_strategy_stock import market, stock_options


class StockStrategyTests(TestCase):
    def setUp(self):
        _, self.client, _, _ = self.enterContext(market(download=stock_options))
        self.engine = OptionStrategyEngine()
        self.call = self.engine.covered_call("RELIANCE", stock_entry=1200, strike=1250)
        self.put = self.engine.protective_put("RELIANCE", stock_entry=1200, strike=1150)

    def prices(self, plan):
        option = plan.resolve_legs(self.client)[plan.legs[0].name]
        return {option["symbol"]: 20}

    def test_shortcuts(self):
        self.assertEqual(self.call, BreezeX.covered_call("RELIANCE", stock_entry=1200, strike=1250))
        self.assertEqual(self.put, BreezeX.protective_put("RELIANCE", stock_entry=1200, strike=1150))
        self.assertEqual(self.call.config.exchange, "NSE")
        self.assertEqual(self.engine.get_strategy_config()["exchange"], "INDEX")

    def test_inferred_and_pinned_shares(self):
        for build, strike in ((self.engine.covered_call, 1250), (self.engine.protective_put, 1150)):
            draft = build("RELIANCE", stock_entry=1190, strike="OTM", lots=2)
            fixed = draft.pin_contracts(self.client, spot_price=1200)
            self.assertEqual(fixed.legs[0].strike, strike)
            self.assertEqual(fixed.to_dict()["legs"]["stock"]["units"], 1000)
            self.assertIsNone(draft.shares)
            rows = fixed.resolve_legs(self.client)
            self.assertEqual(rows["stock"]["units"], abs(rows[fixed.legs[0].name]["units"]))
            self.assertEqual(rows["stock"]["entry_price"], 1190)

    def test_quantity_and_exchange_guards(self):
        for shares in (499, 501):
            with self.assertRaisesRegex(ValidationError, "500 shares"):
                self.engine.covered_call("RELIANCE", stock_entry=1200, shares=shares,
                                         strike=1250).resolve_legs(self.client)
        with self.assertRaises(ValidationError):
            self.engine.protective_put("NIFTY", stock_entry=25000).resolve_legs(self.client, spot_price=25000)
        for args in (dict(exchange="INDEX"), dict(shares=True), dict(shares=0), dict(shares=1.5)):
            with self.assertRaises(ValidationError):
                self.engine.protective_put("RELIANCE", stock_entry=1200, **args)
        for entry in (0, -1, "NaN", 1200.001):
            with self.assertRaises(ValidationError):
                self.engine.covered_call("RELIANCE", stock_entry=entry)

    def test_edits_and_automation(self):
        for plan in (self.call, self.put):
            with self.assertRaises(ValidationError):
                plan.to_automation_kwargs()
            with self.assertRaises(ValidationError):
                plan.remove_leg(plan.legs[0].name)
            with self.assertRaises(ValidationError):
                plan.update_leg(plan.legs[0].name, instrument="PE" if plan == self.call else "CE")

    def test_payoffs_with_costs(self):
        for plan, profit, loss, root, net in ((self.call, 34500, 590500, 1181, 10000),
                                              (self.put, Decimal("Infinity"), 35500, 1221, -10000)):
            report = plan.get_expiry_payoff(self.client, premiums=self.prices(plan), total_costs=500)
            self.assertEqual((report["max_profit"], report["max_loss"]), (profit, loss))
            self.assertEqual(report["breakevens"], [root])
            self.assertEqual(report["net_premium"], net)

    def test_funding_excludes_existing_shares(self):
        for plan, margin, amount in ((self.call, {"short_call": 50000}, 50000), (self.put, None, 10000)):
            report = plan.estimate_capital(self.client, premiums=self.prices(plan), margin_per_lot=margin)
            self.assertEqual(report["legs"]["stock"]["cost_basis"], 600000)
            self.assertEqual(report["capital_required"], amount)

    def test_chart_has_linear_share_leg(self):
        for plan in (self.call, self.put):
            page = plan.plot_payoff(self.client, premiums=self.prices(plan))
            data = json.loads(page.split('type="application/json">')[1].split("</script>")[0])
            stock, option = data["legs"]
            self.assertEqual((stock["k"], stock["price"], stock["units"]), (None, 1200, 500))
            self.assertEqual(option["price"], 20)
