"""Cross-feature validation on synthetic contracts and offline PAPER ledgers."""
from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from breezex import BacktestEngine, OptionStrategyEngine, trading_calendar
from checks.check_option_strategy_adjustments import RULES, bind, expiries, market, quote_preview
from checks.check_option_strategy_capital import spread
from checks.check_option_strategy_optimization import example


class Phase11Tests(TestCase):
    def test_capital_payoff_and_settlement_share_pinned_contracts(self):
        with market() as (_, client, _, _):
            plan = spread().pin_contracts(client, spot_price=25000)
            legs = plan.resolve_legs(client)
            premiums = {legs["lower"]["symbol"]: 100, legs["upper"]["symbol"]: 70}
            funding = plan.estimate_capital(client, premiums=premiums, margin_per_lot={"upper": 12000})
            payoff = plan.get_expiry_payoff(client, premiums=premiums)
            grid = plan.simulate_expiry(client, [24900, 25030, 25100], premiums=premiums)
            debit = funding["premium_paid"] - funding["premium_received"]
            self.assertEqual(debit, payoff["max_loss"])
            self.assertEqual(grid.pnl.tolist(), [-debit, 0, payoff["max_profit"]])

    def test_expiry_replay_matches_settlement(self):
        with market() as (_, client, _, _):
            plan = OptionStrategyEngine().straddle("NIFTY", strike=25000, expiry="2026-12-29")
            premiums = {r["symbol"]: 100 for r in plan.resolve_legs(client).values()}
            expected = plan.simulate_expiry(client, [25300], premiums=premiums).pnl.iloc[0]
            engine = BacktestEngine(mode="POSITIONAL", brokerage=1)
            engine.set_entry_conditions(("call_close", "==", 100))
            def bars(final):
                times = pd.date_range("2026-12-29 15:27", periods=3, freq="min")
                prices = [100, 100, final]
                return pd.DataFrame(dict(timestamp=times, open=prices, high=prices, low=prices, close=prices))
            # One tick of residual time value on each option, plus four brokerage charges.
            after_close = trading_calendar._local("2026-12-29T16:00:00")
            with patch.object(trading_calendar, "_now", return_value=after_close):
                replay = plan.backtest(engine, {"call": bars(300.05), "put": bars(.05)}, lot_size=65)
            self.assertEqual(replay.EXIT_REASON.iloc[-1], "EXPIRY")
            self.assertEqual(replay.NET_PNL.iloc[-1], Decimal(str(expected)) + Decimal("6.50") - 4)

    def test_adjustment_protection_and_reentry_keep_selected_strikes(self):
        with market(download=expiries) as (bot, client, prices, poll):
            bind(bot, client, prices)
            bot.set_combined_premium_protection("trend", target=20)
            bot.set_adjustment_rules("trend", rules=RULES, reentry_after=["PREMIUM_TARGET"])
            bot.set_reentry_rules("trend", cooldown_seconds=60, max_trades=3)
            bot.start()
            poll(0, 25000)
            prices["NIFTY"] = 25040
            preview = quote_preview(bot, prices)
            adjustment = poll(0, 25040)["execution"]
            selected = preview["legs"]["put"]["contract"]["symbol"]
            for leg in adjustment["legs"].values():
                prices[leg["symbol"]] = 75
            self.assertEqual(poll(0, 25040)["reason"], "PREMIUM_TARGET")
            self.assertFalse(client._stream.ticks.paper.open_costs)
            self.assertEqual(poll(2, 25040)["execution"]["legs"]["put"]["symbol"], selected)
            self.assertEqual(bot.get_reentry_status("trend")["blocked_reason"], "MAX_TRADES")
            for leg in adjustment["legs"].values():
                prices[leg["symbol"]] = 77
            self.assertEqual(poll(3, 24950)["execution"]["status"], "FILLED")
            self.assertFalse(client._stream.ticks.paper.open_costs)

    def test_optimized_replay_and_trade_report_reconcile(self):
        plan, engine, candles, settings = example()
        search = plan.optimize(engine, candles, {"target": [50, None], "lots_multiplier": [1, 2]},
                               objective="net_pnl", workers=2, **settings)
        direct = plan.backtest(engine, candles, **settings, **search["best_params"])
        report = engine.get_backtest_report(direct)
        self.assertEqual(report["summary"]["closed_trades"], 1)
        self.assertEqual(report["summary"]["net_pnl"], search["best_score"])
        self.assertEqual(direct.long_call_pnl.iloc[-1] + direct.short_call_pnl.iloc[-1], 146)
