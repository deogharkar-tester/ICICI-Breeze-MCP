from unittest import TestCase

import pandas as pd

from breezex import BacktestEngine, ValidationError


def candles():
    return pd.DataFrame(dict(timestamp=pd.date_range("2026-01-27 15:27", periods=3, freq="min"),
                             open=[11, 10, 8], high=[12, 12, 9], low=[10, 9, 6], close=[11, 10, 7]))


def engine(**kwargs):
    bt = BacktestEngine(mode="POSITIONAL", initial_capital=1000)
    terms = dict(symbol="demo", instrument="FUT", expiry="2026-01-27", lot_size=25)
    bt.prepare_derivative_data(candles(), **(terms | kwargs))
    bt.set_entry_conditions(("close", "==", 11))
    return bt


class DerivativeTests(TestCase):
    def test_future(self):
        bt = engine(margin_per_lot=400)
        bt.set_position_sizing(lots=2, lot_size=25)
        result = bt.run_backtest(execute_orders=True)
        self.assertEqual(list(result.MARGIN_USED), [0, 800, 0])
        self.assertEqual(result.NET_PNL.iloc[-1], -150)
        self.assertEqual(result.EXIT_REASON.iloc[-1], "EXPIRY")
        self.assertEqual(result.attrs["trades"][0]["symbol"], "DEMO")
        self.assertEqual(result.attrs["contract"], bt.get_backtest_contract())

    def test_short_option(self):
        bt = engine(instrument="PE", strike=110, direction="SHORT", margin_per_lot=450)
        bt.set_position_sizing(allocation_percent=95, lot_size=25)
        bt.set_exit_conditions(("close", "==", 10))
        result = bt.run_backtest(execute_orders=True)
        self.assertEqual(list(result.POSITION_QTY), [0, -50, 0])
        self.assertEqual(result.MARGIN_USED.iloc[1], 900)
        self.assertEqual(result.NET_PNL.iloc[-1], 100)
        self.assertEqual([t["transaction_type"] for t in result.attrs["trades"]], ["SELL", "BUY"])

    def test_long_option(self):
        result = engine(instrument="CE", strike=100).run_backtest(execute_orders=True)
        self.assertEqual(result.MARGIN_USED.iloc[1], 250)
        self.assertEqual(result.NET_PNL.iloc[-1], -75)

    def test_short_stop(self):
        bt = engine(direction="SHORT")
        bt.set_position_sizing(risk_percent=5, lot_size=25)
        bt.set_stoploss(points=2)
        result = bt.run_backtest(execute_orders=True)
        self.assertEqual(result.EXIT_REASON.iloc[1], "STOPLOSS")
        self.assertEqual(result.NET_PNL.iloc[-1], -50)

    def test_invalid_terms(self):
        for change in (dict(instrument="CE"), dict(strike=25), dict(lot_size=0),
                       dict(instrument="PE", strike=100, direction="SHORT"),
                       dict(expiry="2026-01-23"), dict(expiry="2026-01-25")):
            with self.subTest(change=change), self.assertRaises(ValidationError):
                engine(**change)

    def test_invalid_quantity(self):
        bt = engine()
        with self.assertRaises(ValidationError):
            bt.run_backtest(execute_orders=True, quantity=1)
        bt.set_position_sizing(lots=1, lot_size=10)
        with self.assertRaises(ValidationError):
            bt.replay_candles()

    def test_no_credit(self):
        result = engine(margin_per_lot=1001).run_backtest(execute_orders=True)
        self.assertEqual(result.attrs["orders"][0]["status"], "REJECTED")
        self.assertEqual(result.attrs["trades"], [])

    def test_manual(self):
        r = engine(instrument="PE", strike=100).replay_candles()
        r.step()
        short = r.place_order("SELL", 25)
        limit = r.place_order("BUY", 25, "LIMIT", price=1, validity="GTC")
        list(r)
        self.assertEqual(r.get_order_status(short), "REJECTED")
        self.assertEqual(r.get_order_status(limit), "CANCELLED")
        with self.assertRaises(ValidationError):
            r.place_order("BUY", 25, validity="GTC")

    def test_truncated_and_snapshot(self):
        bt = engine()
        bt.prepare_derivative_data(candles().iloc[:2], symbol="demo", instrument="FUT",
                                   expiry="2026-01-27", lot_size=25)
        replay = bt.replay_candles(execute_orders=True)
        bt.prepare_backtest_data(candles())
        self.assertIsNone(bt.get_backtest_contract())
        list(replay)
        self.assertEqual(replay.get_position()["quantity"], 25)
        self.assertEqual(len(replay.get_tradebook()), 1)

    def test_mismatched_candles_preserve_previous_contract(self):
        bt = engine()
        for fields in [dict(strike=110), dict(expiry="2026-01-28"), dict(right="put"),
                       dict(strike=[100, 100, 110])]:
            with self.subTest(fields=fields), self.assertRaises(ValidationError):
                bt.prepare_derivative_data(candles().assign(**fields), symbol="demo", instrument="CE",
                                           strike=100, expiry="2026-01-27", lot_size=25)
        self.assertEqual(bt.get_backtest_contract()["instrument"], "FUT")

    def test_default_lot_and_explicit_sizing(self):
        bt = engine()
        self.assertEqual(bt.get_position_sizing()["units"], 25)
        with self.assertRaises(ValidationError):
            bt.set_position_sizing(quantity=1)
        bt.set_position_sizing(lots=3)
        self.assertEqual(bt.get_position_sizing()["units"], 75)
        bt.clear_position_sizing()
        self.assertEqual(bt.get_position_sizing()["units"], 25)
