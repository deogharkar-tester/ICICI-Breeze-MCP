from unittest import TestCase

from breezex import BacktestEngine, ValidationError
from .test_backtest_multileg import bars, engine, legs
from .test_backtest_reports import setup_engine


def member(prices, settle=True):
    bt = BacktestEngine(mode="POSITIONAL", brokerage=1)
    bt.prepare_backtest_data(bars(prices))
    bt.set_entry_conditions(("close", "==", 99))
    bt.set_trading_session(settle_at_end=settle)
    return bt


class PortfolioTests(TestCase):
    def setUp(self):
        self.bt = BacktestEngine(initial_capital=1000)
        self.a = member([99, 100, 110, 108])
        self.b = member([99, 100, 90, 92])
        self.members = dict(a=self.a, b=self.b)

    def test_reconciliation(self):
        p = self.bt.run_portfolio_backtest(self.members, allocations=dict(a=60, b=30))
        frame = p["result"]
        self.assertEqual(frame.attrs["idle_cash"], 100)
        self.assertEqual(frame.EQUITY.tolist(), [1000, 998, 998, 996])
        self.assertEqual(p["summary"]["max_drawdown"], 4)
        self.assertEqual(p["summary"]["total_charges"], 4)
        self.assertEqual(p["summary"]["closed_trades"], 2)
        self.assertEqual(p["comparison"].contribution_pct.sum(), p["summary"]["return_pct"])
        self.assertEqual(frame.MARGIN_USED.tolist(), [0, 200, 200, 0])
        self.assertEqual(self.a.cash, 100000)
        self.assertIn("Equity curve", self.bt.plot_backtest(frame))

    def test_insufficient_allocation(self):
        p = self.bt.run_portfolio_backtest(self.members, allocations=dict(a=10, b=90))
        self.assertEqual(p["summary"]["rejected_orders"], 1)
        self.assertEqual(p["summary"]["net_pnl"], -10)
        self.assertEqual(p["results"]["a"].attrs["trades"], [])

    def test_open(self):
        self.b.set_trading_session()
        p = self.bt.run_portfolio_backtest(self.members)
        self.assertEqual(p["summary"]["open_trades"], 1)
        self.assertEqual(p["summary"]["unrealized_pnl"], -8)
        log = self.bt.get_trade_log(p["result"])
        self.assertEqual(log.mtm_pnl.sum(), -3)
        self.assertEqual(log.set_index("member").loc["b", "mark_price"], 92)

    def test_baskets(self):
        opts = dict(legs=legs(), symbol="DEMO", expiry="2026-01-27", lot_size=25)
        spec = dict(engine=engine(brokerage=1), multileg=opts)
        p = self.bt.run_portfolio_backtest(dict(a=spec, b=spec))
        r = self.bt.get_backtest_report(p["result"])
        self.assertEqual(len(r["trade_log"]), 4)
        self.assertEqual(len(r["trades"]), 2)
        self.assertEqual(r["fills"].order_id.nunique(), 8)
        self.assertEqual(set(r["trades"].member), {"a", "b"})
        self.assertEqual(p["summary"]["net_pnl"], 92)
        self.assertEqual(self.bt.monte_carlo(p["result"], simulations=2)["baseline"]["net_pnl"], 92)

    def test_mixed(self):
        opts = dict(legs=legs(), symbol="DEMO", expiry="2026-01-27", lot_size=25)
        spec = dict(engine=engine(), multileg=opts)
        p = self.bt.run_portfolio_backtest(dict(a=spec, b=dict(engine=self.a, quantity=2)))
        self.assertEqual(p["summary"]["closed_trades"], 2)
        self.assertEqual(p["summary"]["net_pnl"], 64)

    def test_comparison(self):
        p = self.bt.run_portfolio_backtest(self.members)
        self.assertEqual(p["comparison"].index.tolist(), ["a", "b"])
        self.assertTrue(p["correlation"].isna().all().all())
        ranked = self.bt.compare_strategies(p["results"], objective="max_drawdown")
        self.assertEqual(ranked.index[0], "a")
        reverse = self.bt.compare_strategies(p["results"], objective="net_pnl", maximize=False)
        self.assertEqual(reverse.index[0], "b")
        ranked = self.bt.compare_strategies(p["results"], objective="sharpe_ratio")
        self.assertTrue(ranked["rank"].isna().all())

    def test_correlation(self):
        a = setup_engine()
        p = self.bt.run_portfolio_backtest(dict(first=a, other=a))
        self.assertAlmostEqual(p["correlation"].loc["first", "other"], 1.0)

    def test_misaligned(self):
        with self.assertRaises(ValidationError):
            self.bt.run_portfolio_backtest(dict(first=self.a, other=setup_engine()))

    def test_invalid_weights(self):
        for alloc in [dict(a=80, b=21), dict(a=0, b=90), dict(a=50), dict(a=True, b=50)]:
            with self.assertRaises(ValidationError):
                self.bt.run_portfolio_backtest(self.members, allocations=alloc)

    def test_invalid_input(self):
        for strategies in [dict(a=self.a), dict(a=self.a, b=1), dict(a={}, b=self.b)]:
            with self.assertRaises(ValidationError):
                self.bt.run_portfolio_backtest(strategies)
        with self.assertRaises(ValidationError):
            self.bt.compare_strategies(dict(a=self.a.run_backtest(), b=self.b.run_backtest()))

    def test_equal_allocation_rounding(self):
        p = self.bt.run_portfolio_backtest(dict(a=self.a, b=self.b, c=self.a))
        self.assertEqual(sum(p["result"].attrs["allocations"].values()), 1000)
        self.assertEqual(p["result"].attrs["idle_cash"], 0)

    def test_close_order(self):
        self.b.set_trading_session(max_holding_bars=1)
        p = self.bt.run_portfolio_backtest(self.members)
        self.assertEqual(self.bt.get_trade_log(p["result"]).member.tolist(), ["b", "a"])
