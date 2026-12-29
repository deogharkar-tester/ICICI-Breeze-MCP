from datetime import timedelta
from unittest import TestCase
from unittest.mock import patch

from breezex import ValidationError, trading_calendar as cal
from checks.check_strategy_execution import simulation
from checks.check_strategy_fno import market


class StrategyRiskTests(TestCase):
    def setUp(self):
        self.bot, self.client, self.step = self.enterContext(simulation())

    def test_loss_latch_and_exit(self):
        self.bot.set_strategy_risk("trend", max_loss=10, exit_on_breach=True)
        self.bot.start()
        self.step(0, 105)
        event = self.step(0, 100)
        self.assertEqual(event["reason"], "STRATEGY_MAX_LOSS")
        self.assertEqual(event["execution"]["status"], "FILLED")
        self.assertEqual(self.bot.get_risk_status("trend")["realized_pnl"], -10)
        self.assertEqual(self.step(1, 106)["execution"]["reason"], "STRATEGY_MAX_LOSS")
        with self.assertRaises(ValidationError):
            self.bot.clear_risk_limits("trend")

    def test_profit_guard_does_not_block_signal_exit(self):
        self.bot.set_portfolio_risk(self.client, max_profit=6)
        self.bot.start()
        self.step(0, 101)
        self.step(0, 104)
        self.assertEqual(self.bot.get_risk_status()["breach"], "MAX_PROFIT")
        self.assertEqual(self.step(1, 99)["execution"]["status"], "FILLED")
        self.assertEqual(self.bot.get_risk_status()["gross_pnl"], -4)
        self.assertEqual(self.step(2, 102)["execution"]["reason"], "PORTFOLIO_MAX_PROFIT")

    def test_drawdown_and_next_day(self):
        self.bot.set_strategy_risk("trend", max_drawdown=4, exit_on_breach=True)
        self.bot.start()
        self.step(0, 105)
        self.step(0, 110)
        event = self.step(0, 108)
        self.assertEqual(event["reason"], "STRATEGY_MAX_DRAWDOWN")
        status = self.bot.get_risk_status("trend")
        self.assertEqual((status["peak_pnl"], status["drawdown"]), (10, 4))
        with patch.object(cal, "_now", return_value=cal._now() + timedelta(days=1)):
            status = self.bot.get_risk_status("trend")
            self.assertEqual(status["gross_pnl"], 0)
            self.assertIsNone(status["breach"])

    def test_exposure_boundary(self):
        self.bot.set_strategy_risk("trend", max_exposure=202)
        self.bot.start()
        self.assertEqual(self.step(0, 102)["execution"]["reason"], "STRATEGY_MAX_EXPOSURE")
        self.assertEqual(self.step(1, 101)["execution"]["status"], "FILLED")

    def test_tighter_limit(self):
        self.bot.set_portfolio_risk(self.client, max_exposure=200)
        self.bot.set_strategy_risk("trend", max_exposure=500)
        self.bot.start()
        self.assertEqual(self.step(0, 101)["execution"]["reason"], "PORTFOLIO_MAX_EXPOSURE")
        self.assertFalse(self.client._stream.ticks.paper.orders)

    def test_stale_marks_block_new_entries(self):
        self.bot.set_portfolio_risk(self.client, max_loss=100)
        self.client.place_order("RELIANCE", exchange="NSE", quantity=1, transaction_type="BUY",
                                order_type="LIMIT", price=101, paper_price=101)
        self.client.get_cached_tick.return_value = None
        self.assertEqual(self.bot.get_risk_status()["blocked_reason"], "STALE_QUOTE")
        self.bot.set_strategy_risk("trend", max_loss=5)
        self.assertEqual(self.bot.get_risk_status("trend")["positions"], 0)

    def test_manual_close_attribution(self):
        self.bot.set_strategy_risk("trend", max_loss=4)
        self.bot.start()
        self.step(0, 105)
        self.client.exit_position("RELIANCE", price=103, paper_price=103)
        self.assertEqual(self.bot.get_risk_status("trend")["breach"], "MAX_LOSS")
        self.client.place_order("RELIANCE", exchange="NSE", quantity=1, transaction_type="BUY",
                                order_type="LIMIT", price=102, paper_price=102)
        self.assertEqual(self.bot.get_risk_status("trend")["positions"], 0)

    def test_carry_blocks_daily_pnl(self):
        self.bot.set_strategy_risk("trend", max_loss=10)
        self.bot.start()
        self.step(0, 105)
        tomorrow = cal._now() + timedelta(days=1)
        self.client.get_cached_tick.return_value = dict(ltp=104, last_trade_time=tomorrow)
        with patch.object(cal, "_now", return_value=tomorrow):
            self.assertEqual(self.bot.get_risk_status("trend")["blocked_reason"], "CARRIED_POSITION")

    def test_exit_retry_when_blocked(self):
        self.bot.set_strategy_risk("trend", max_loss=2, exit_on_breach=True)
        self.bot.start()
        self.step(0, 105)
        with patch.object(self.client, "exit_position", side_effect=ValidationError("Blocked")):
            self.assertEqual(self.step(0, 104)["execution"]["status"], "BLOCKED")
        self.assertEqual(self.step(0, 108)["execution"]["status"], "FILLED")

    def test_dynamic_entry_cap(self):
        self.bot.clear_auto_execution("trend")
        self.client.allocate_capital("trend", 10000, total_capital=10000)
        self.bot.set_auto_execution("trend", self.client, allocation_percent=100)
        self.bot.set_strategy_risk("trend", max_exposure=5000)
        self.bot.start()
        report = self.step(0, 102)["execution"]
        self.assertEqual(report["reason"], "STRATEGY_MAX_EXPOSURE")
        self.assertIsNone(self.bot.get_auto_execution("trend")["quantity"])

    def test_stale_external_position_blocks_entry_but_leaves_it_alone(self):
        with market() as (bot, client, prices, poll):
            client.place_order("RELIANCE", exchange="NSE", quantity=1, transaction_type="BUY",
                               order_type="LIMIT", price=101, paper_price=101)
            bot.set_fno_execution("trend", client, product="CALL")
            prices[bot.preview_fno_contract("trend", spot_price=25000)["symbol"]] = 101
            bot.set_portfolio_risk(client, max_loss=5, exit_on_breach=True)
            bot.start()
            self.assertEqual(poll(0, 25000)["execution"]["reason"], "PORTFOLIO_STALE_QUOTE")
            prices["RELIANCE"] = 90
            self.assertEqual(poll(1, 25000)["execution"]["reason"], "PORTFOLIO_MAX_LOSS")
            self.assertEqual(client.get_net_quantity("RELIANCE", mode="PAPER"), 1)

    def test_validation_and_clear(self):
        for options in ({}, {"max_loss": 0}, {"max_positions": False}, {"max_exposure": -1},
                        {"max_profit": float("nan")}, {"max_drawdown": 1, "exit_on_breach": 1}):
            with self.assertRaises(ValidationError):
                self.bot.set_strategy_risk("trend", **options)
        self.bot.set_strategy_risk("trend", max_loss=1)
        self.bot.clear_risk_limits("trend")
        self.assertIsNone(self.bot.get_risk_status("trend"))
        self.client.set_trading_mode("LIVE", confirm_live=True)
        with self.assertRaises(ValidationError):
            self.bot.set_portfolio_risk(self.client, max_positions=1)


class PortfolioRiskTests(TestCase):
    def test_concurrent_paper_cap(self):
        with market() as (bot, client, prices, poll):
            bot.set_fno_execution("trend", client, product="CALL")
            name = bot.preview_fno_contract("trend", spot_price=25000)["symbol"]
            bot.create_strategy("stock", "RELIANCE")
            bot.set_signal_rules("stock", entry=("close", ">", 100))
            bot.set_auto_execution("stock", client, quantity=2)
            client.get_live_freshness.return_value["RELIANCE"] = {"is_fresh": True}
            prices.update({name: 101, "RELIANCE": 102})
            bot.set_portfolio_risk(client, max_positions=1)
            for label in ("trend", "stock"):
                bot.set_strategy_risk(label, max_loss=20)
            poll(0, 25000)
            bot.start()
            results = bot.run_multi_strategy_cycle(client, lambda e: e["execution"])
            reports = [row["result"] for row in results.values()]
            self.assertCountEqual([r.get("reason", r["status"]) for r in reports],
                                  ["FILLED", "PORTFOLIO_MAX_POSITIONS"])
            self.assertCountEqual([bot.get_risk_status(label)["positions"] for label in results], [1, 0])

    def test_basket_gross_limit_and_forced_exit(self):
        with market() as (bot, client, prices, poll):
            bot.set_multileg_execution("trend", client, legs={
                "long":dict(instrument="CE", direction="LONG"),
                "short":dict(instrument="CE", direction="SHORT", strike="OTM")})
            legs = bot.preview_multileg_contracts("trend", spot_price=25000)
            lower, upper = [leg["contract"]["symbol"] for leg in legs.values()]
            prices.update({lower: 100, upper: 70})
            bot.set_portfolio_risk(client, max_exposure=10000)
            bot.start()
            self.assertEqual(poll(0, 25000)["execution"]["reason"], "PORTFOLIO_MAX_EXPOSURE")
            bot.set_portfolio_risk(client, max_loss=325, exit_on_breach=True)
            self.assertEqual(poll(1, 25000)["execution"]["status"], "FILLED")
            prices[upper] = 75
            event = poll(1, 25000)
            self.assertEqual(event["reason"], "PORTFOLIO_MAX_LOSS")
            self.assertEqual(event["execution"]["gross_pnl"], -325)
            self.assertFalse(client._stream.ticks.paper.open_costs)
