from decimal import Decimal
from unittest import TestCase

import pandas as pd

from breezex import BacktestEngine, ValidationError


def engine(capital=10000, prices=(100, 100, 120, 100, 90)):
    bt = BacktestEngine(initial_capital=capital)
    bt.prepare_backtest_data(pd.DataFrame({
        "timestamp": pd.date_range("2026-01-05 09:15", periods=len(prices), freq="min"),
        "open": prices, "low": prices, "high": prices, "close": prices,
        "entry": [i % 2 == 0 for i in range(len(prices))],
    }))
    bt.set_entry_conditions("entry")
    bt.set_exit_conditions(("entry", "==", False))
    return bt


class BacktestCapitalTests(TestCase):
    def test_fixed_and_override(self):
        bt = engine()
        bt.set_position_sizing(quantity=12)
        self.assertEqual(bt.run_backtest(execute_orders=True).POSITION_QTY.iloc[1], 12)
        bt.set_position_sizing(lots=2, lot_size=10)
        self.assertEqual(bt.run_backtest(execute_orders=True).POSITION_QTY.iloc[1], 20)
        self.assertEqual(bt.run_backtest(execute_orders=True, quantity=30).POSITION_QTY.iloc[1], 30)
        with self.assertRaises(ValidationError):
            bt.run_backtest(execute_orders=True, quantity=11)
        bt.clear_position_sizing()
        self.assertEqual(bt.run_backtest(execute_orders=True).POSITION_QTY.iloc[1], 1)

    def test_compound_only_realized(self):
        bt = engine()
        for compound, second in [(False, 50), (True, 55)]:
            bt.set_position_sizing(allocation_percent=50, compound=compound)
            result = bt.run_backtest(execute_orders=True)
            self.assertEqual(result.POSITION_QTY.tolist(), [0, 50, 0, second, 0])
            self.assertEqual(result.BALANCE.tolist()[:3], [10000, 10000, 11000])
            self.assertEqual(result.attrs["capital"]["balance"], 11000 - 10 * second)
            self.assertEqual(bt.cash, 10000)

    def test_risk_budget_lots_and_margin_cap(self):
        bt = engine()
        bt.set_position_sizing(risk_percent=1, lot_size=5)
        with self.assertRaises(ValidationError):
            bt.run_backtest(execute_orders=True)
        bt.set_stoploss(points=3)
        result = bt.run_backtest(execute_orders=True)
        self.assertEqual(result.POSITION_QTY.iloc[1], 30)
        bt.set_stoploss(percent=0.5)
        self.assertEqual(bt.run_backtest(execute_orders=True).POSITION_QTY.iloc[1], 100)

    def test_adverse_gap_and_no_lookahead(self):
        for price, expected in [(100, 50), (123, 40)]:
            bt = engine(prices=(100, price))
            bt.set_position_sizing(allocation_percent=50, lot_size=5)
            replay = bt.replay_candles(execute_orders=True)
            replay.step()
            self.assertIsNone(replay.get_order_details("SIM-1")["quantity"])
            replay.step()
            self.assertEqual(replay.get_position()["quantity"], expected)
            self.assertEqual(replay.get_capital_status()["margin_used"], price * expected)

    def test_fixed_rejection_and_no_affordable_lot(self):
        bt = engine(100, (90, 101))
        for sizing in (dict(quantity=1), dict(allocation_percent=50), dict(lots=1, lot_size=2)):
            bt.set_position_sizing(**sizing)
            result = bt.run_backtest(execute_orders=True)
            self.assertEqual(result.attrs["orders"][0]["status"], "REJECTED")
            self.assertFalse(result.attrs["trades"])
            self.assertEqual(result.AVAILABLE_CAPITAL.iloc[-1], 100)

    def test_margin_partial_short_and_reverse(self):
        bt = engine(1000, (100, 100, 90, 80, 70))
        bt.set_position_sizing(quantity=10, margin_percent=20)
        r = bt.replay_candles()
        r.step()
        r.place_order("SELL", 40)
        r.step()
        self.assertEqual(r.get_capital_status()["margin_utilization"], 80)
        r.place_order("BUY", 10)
        r.step()
        self.assertEqual(r.get_capital_status()["margin_used"], 600)
        self.assertEqual(r.get_capital_status()["available_capital"], 500)
        r.place_order("BUY", 40)
        r.step()
        self.assertEqual(r.get_capital_status()["balance"], 1700)
        self.assertEqual(r.get_capital_status()["margin_used"], 160)
        r.place_order("SELL", 10)
        r.step()
        self.assertEqual(r.get_capital_status()["available_capital"], 1600)
        r.reset()
        self.assertEqual(r.get_capital_status()["available_capital"], 1000)

    def test_rejected_reversal_is_atomic(self):
        bt = engine(1000, (100, 100, 80, 80))
        r = bt.replay_candles()
        r.step()
        r.place_order("BUY", 10)
        r.step()
        before = r.get_capital_status()
        key = r.place_order("SELL", 21)
        r.step()
        self.assertEqual(r.get_order_status(key), "REJECTED")
        self.assertEqual(r.get_capital_status(), before)
        self.assertEqual(r.get_position()["quantity"], 10)
        r.place_order("SELL", 10)
        r.step()
        self.assertEqual(r.get_capital_status()["available_capital"], 800)

    def test_protective_exit_can_exhaust_capital(self):
        bt = engine(1000, (100, 100, 40, 40))
        bt.set_position_sizing(quantity=20, margin_percent=50)
        bt.set_stoploss(points=5)
        result = bt.run_backtest(execute_orders=True)
        self.assertEqual(result.POSITION_QTY.tolist(), [0, 20, 0, 0])
        self.assertEqual(result.attrs["capital"]["balance"], -200)
        self.assertIsNone(result.attrs["capital"]["margin_utilization"])
        self.assertEqual(result.attrs["orders"][-1]["status"], "REJECTED")

    def test_decimal_risk_and_snapshot(self):
        bt = engine(1000)
        bt.set_position_sizing(risk_percent=Decimal("0.03"), margin_percent=10)
        bt.set_stoploss(points="0.1")
        r = bt.replay_candles(execute_orders=True)
        bt.clear_position_sizing()
        bt.configure_backtest(initial_capital=2000)
        r.step()
        r.step()
        self.assertEqual(r.get_position()["quantity"], 3)
        self.assertEqual(r.get_capital_status()["available_capital"], 970)

    def test_invalid_sizing_and_manual_lots(self):
        bt = engine()
        bt.set_position_sizing(lots=2, lot_size=5)
        for invalid in ({}, {"quantity": 0}, {"quantity": True}, {"lots": 1},
                        {"lots": 2, "lot_size": 0}, {"quantity": 1, "lot_size": 2},
                        {"risk_percent": 5, "quantity": 5}, {"risk_percent": -1},
                        {"allocation_percent": 101}, {"quantity": 5, "compound": 1},
                        {"quantity": 5, "margin_percent": 0}):
            with self.assertRaises(ValidationError):
                bt.set_position_sizing(**invalid)
        r = bt.replay_candles()
        r.step()
        with self.assertRaises(ValidationError):
            r.place_order("BUY", 2)
        order = r.place_order("BUY", 5)
        with self.assertRaises(ValidationError):
            r.modify_order(order, quantity=6)
        self.assertEqual(r.get_order_details(order)["quantity"], 5)

    def test_atr_risk_and_zero_budget(self):
        bt = engine(10000, (100, 105, 110, 115))
        bt.set_stoploss(atr_multiplier=2, atr_period=2)
        bt.set_position_sizing(risk_percent=1, lot_size=2)
        result = bt.run_backtest(execute_orders=True)
        self.assertEqual(result.attrs["orders"][0]["status"], "REJECTED")
        self.assertEqual(result.attrs["orders"][1]["quantity"], 12)
        self.assertEqual(result.STOPLOSS.iloc[-1], Decimal("107.5"))
        self.assertEqual(bt.get_position_sizing()["lot_size"], 2)

    def test_same_bar_competing_orders_and_margin(self):
        bt = engine(1000)
        r = bt.replay_candles()
        r.step()
        first = r.place_order("BUY", 6)
        second = r.place_order("BUY", 5)
        r.step()
        self.assertEqual(r.get_order_status(first), "FILLED")
        self.assertEqual(r.get_order_status(second), "REJECTED")
        self.assertEqual(r.get_capital_status()["margin_used"], 600)
