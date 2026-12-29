from datetime import datetime
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, InvalidResponseError, ValidationError, api
from breezex.trading_calendar import IST
from checks._fixtures import fixture


class JournalTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.enterContext(patch("breezex.trading_calendar._now",
                                return_value=datetime(2026, 12, 28, 10, tzinfo=IST)))
        self.enterContext(patch.object(api, "fetch", side_effect=AssertionError("Network")))
        self.t = BreezeX(api_key="a", api_secret="b", session_token="c", instrument_dir=root)

    def fill(self, side, qty, price, reference=None):
        return self.t.place_order("RELIANCE", exchange="NSE", transaction_type=side,
                                  quantity=qty, price=price, order_type="LIMIT", paper_price=reference or price)

    def test_empty_and_cancelled(self):
        key = self.fill("BUY", 2, 90, 100)
        self.t.cancel_order(key)
        frame = self.t.get_trade_report()
        self.assertTrue(frame.empty)
        self.assertIn("execution_id", frame.columns)
        summary = self.t.get_performance_summary()
        self.assertEqual(summary["realized_pnl"], 0)
        for field in ("net_realized_pnl", "win_rate_pct", "profit_factor", "best_trade"):
            self.assertIsNone(summary[field])

    def test_weighted_partial_and_reversal(self):
        self.fill("BUY", 2, 100)
        self.fill("BUY", 3, 110)
        self.fill("SELL", 2, 108)
        self.fill("SELL", 5, 105)
        self.fill("BUY", 2, 104)
        frame = self.t.get_trade_report(" reliance ", exchange="nse")
        self.assertEqual(frame.event.tolist(), ["OPEN", "ADD", "PARTIAL_EXIT", "REVERSE", "CLOSE"])
        self.assertEqual(frame.net_quantity.tolist(), [2, 5, 3, -2, 0])
        self.assertEqual(frame.closed_quantity.tolist(), [0, 0, 2, 3, 2])
        self.assertEqual(frame.realized_pnl.tolist(), [0, 0, 4, -3, 2])
        self.assertEqual(frame.average_before.iloc[2], 106)
        stats = self.t.get_performance_summary(charges=0.25)
        self.assertEqual(stats["realized_pnl"], self.t.get_realized_pnl())
        self.assertEqual(stats["win_rate_pct"], 66.67)
        self.assertEqual(stats["profit_factor"], 2)
        self.assertEqual(stats["max_drawdown"], 3)
        self.assertEqual(stats["net_realized_pnl"], 2.75)
        self.assertEqual(stats["average_pnl"], 1)

    def test_execution_order_and_copy(self):
        key = self.fill("BUY", 5, 90, 100)
        other = self.fill("SELL", 2, 110)
        self.t.modify_order(key, price=101, paper_price=100)
        frame = self.t.get_trade_report()
        self.assertEqual(frame.order_id.tolist(), [other, key])
        self.assertEqual(frame.execution_price.tolist(), [110, 100])
        frame.loc[1, "realized_pnl"] = 999
        self.assertEqual(self.t.get_trade_report().realized_pnl.iloc[1], 20)

    def test_breakeven_and_initial_drawdown(self):
        self.fill("BUY", 3, 100)
        self.fill("SELL", 1, 98)
        self.fill("SELL", 2, 100)
        stats = self.t.get_performance_summary()
        self.assertEqual((stats["breakeven"], stats["losses"], stats["win_rate_pct"]), (1, 1, 0))
        self.assertEqual(stats["max_drawdown"], 2)

    def test_filters_and_short(self):
        self.fill("BUY", 1, 100)
        name = "NIFTY 29 DEC 2026 25000 CALL"
        self.t.place_order(name, exchange="NFO", transaction_type="SELL", quantity=65, price=50,
                           order_type="LIMIT", paper_price=50)
        self.t.exit_position(name, price=49, paper_price=49)
        self.assertEqual(self.t.get_performance_summary(exchange="NFO")["realized_pnl"], 65)
        self.assertEqual(self.t.get_trade_report(name).shape[0], 2)
        self.assertEqual(self.t.get_performance_summary(exchange="NSE")["closing_executions"], 0)

    def test_live_chronology_and_reconciliation(self):
        buy = dict(exchange_code="NSE", stock_code="RELIND", product_type="limit",
                   quantity="2", action="Buy", average_cost="100", order_id="A")
        sell = dict(buy, action="Sell", average_cost="105", order_id="B")
        entry = dict(exchange_code="NSE", stock_code="RELIND", action="B", executed_quantity="2",
                     execution_price="100", exchange_trade_id="11", exchange_trade_time="28-Dec-2026 09:30:00")
        close = dict(entry, action="S", execution_price="105", exchange_trade_id="12",
                     exchange_trade_time="28-Dec-2026 09:31:00")
        def responses():
            return [{"data": data} for data in ([sell, buy], [close], [entry], [])]
        with patch.object(api, "query", side_effect=responses()):
            frame = self.t.get_trade_report(exchange="NSE", mode="LIVE")
        self.assertEqual(frame.execution_id.tolist(), ["11", "12"])
        self.assertEqual(str(frame.timestamp.dt.tz), "Asia/Kolkata")
        with patch.object(api, "query", side_effect=responses()):
            self.assertEqual(self.t.get_performance_summary(mode="LIVE", exchange="NSE")["realized_pnl"], 10)
        with patch.object(api, "query", side_effect=[{"data": [sell]}, {"data": [close]}, {"data": []}]):
            frame = self.t.get_trade_report(mode="LIVE", exchange="NSE", opening_positions={"RELIANCE": (2, 102)})
            self.assertEqual(frame.realized_pnl.tolist(), [6])
        with patch.object(api, "query", side_effect=[{"data": [sell]}, {"data": []}]):
            with self.assertRaises(InvalidResponseError):
                self.t.get_trade_report(mode="LIVE", exchange="NSE")
        self.assertTrue(self.t.get_trade_report().empty)

    def test_bad_inputs(self):
        for kwargs in (dict(exchange="other"), dict(mode="demo"), dict(tradingsymbol=" "),
                       dict(opening_positions={}), dict(charges=-1)):
            with self.assertRaises(ValidationError):
                self.t.get_performance_summary(**kwargs)
