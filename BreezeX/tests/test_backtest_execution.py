from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from breezex import BacktestEngine, ValidationError


def bars():
    return pd.DataFrame({
        "timestamp": pd.date_range("2026-01-05 09:15", periods=6, freq="min"),
        "open": [100, 102, 110, 99, 90, 101],
        "high": [120, 105, 115, 102, 95, 103],
        "low": [80, 98, 108, 96, 85, 97],
        "close": [101, 104, 112, 98, 93, 100],
    })


class ExecutionTests(TestCase):
    def setUp(self):
        self.bt = BacktestEngine()
        self.bt.prepare_backtest_data(bars())
        self.r = self.bt.replay_candles()
        self.r.step()

    def test_next_open_and_last_candle(self):
        r = self.r
        order = r.place_order("buy", 2)
        self.assertEqual(r.get_order_status(order), "OPEN")
        self.assertIsNone(r.get_execution_price(order))
        r.step()
        self.assertEqual(r.get_order_status(order), "FILLED")
        self.assertEqual(r.get_execution_price(order), 102)
        self.assertEqual(r.get_order_details(order)["filled_at"], r.current_candle.timestamp)
        list(r)
        last = r.place_order("SELL", 2)
        self.assertIsNone(r.step())
        self.assertEqual(r.get_order_status(last), "OPEN")
        self.assertEqual(len(r.get_tradebook()), 1)

    def test_limit_touch_through_and_gap(self):
        for mode, status in [("TOUCH", "FILLED"), ("THROUGH", "OPEN")]:
            r = self.bt.replay_candles(limit_fill=mode)
            r.step()
            buy = r.place_order("BUY", 1, "LIMIT", price=98)
            sell = r.place_order("SELL", 1, "LIMIT", price=106)
            r.step()
            self.assertEqual(r.get_order_status(buy), status)
            self.assertEqual(r.get_order_status(sell), "OPEN")
            r.step()
            self.assertEqual(r.get_execution_price(sell), 110)

    def test_stop_market_and_stop_limit_gap(self):
        r = self.r
        r.step()
        stop = r.place_order("BUY", 1, "STOP_MARKET", trigger_price=106)
        limited = r.place_order("BUY", 1, "STOPLOSS", trigger_price=106, price=107)
        r.step()
        self.assertEqual(r.get_execution_price(stop), 110)
        self.assertTrue(r.get_order_details(limited)["triggered"])
        self.assertIsNone(r.get_execution_price(limited))
        with self.assertRaises(ValidationError):
            r.modify_order(limited, trigger_price=109)
        r.step()
        self.assertEqual(r.get_execution_price(limited), 99)
        down = r.place_order("SELL", 2, "STOPLOSS", trigger_price=95)
        r.step()
        self.assertEqual(r.get_execution_price(down), 90)

    def test_intrabar_and_open_priority(self):
        r = self.r
        stop = r.place_order("SELL", 1, "STOP_LIMIT", trigger_price=99, price=98)
        market = r.place_order("BUY", 1)
        r.step()
        trades = r.get_tradebook()
        self.assertEqual([t["order_id"] for t in trades], [market, stop])
        self.assertEqual(trades[1]["fill_phase"], "INTRABAR")
        self.assertEqual(trades[1]["execution_price"], 99)
        self.assertEqual(r.get_position()["realized_pnl"], -3)

    def test_modify_cancel_terminal_and_copies(self):
        r = self.r
        order = r.place_order("BUY", 1, "LIMIT", price=88)
        with self.assertRaises(ValidationError):
            r.modify_order(order, quantity=5, price=-2)
        self.assertEqual(r.get_order_details(order)["quantity"], 1)
        r.modify_order(order, quantity=3, price=99)
        other = r.place_order("SELL", 3)
        r.cancel_order(other)
        r.step()
        self.assertEqual(r.get_position()["quantity"], 3)
        self.assertEqual(r.get_execution_price(order), 99)
        self.assertEqual(r.get_order_status(other), "CANCELLED")
        r.get_orderbook()[0]["status"] = "INVALID"
        self.assertEqual(r.get_order_status(order), "FILLED")
        for key in (order, other, "unknown"):
            with self.assertRaises(ValidationError):
                r.cancel_order(key)
            with self.assertRaises(ValidationError):
                r.modify_order(key, quantity=2)

    def test_average_reductions_and_reversals(self):
        r = self.r
        for side, qty in [("BUY", 2), ("BUY", 2), ("SELL", 1), ("SELL", 5)]:
            r.place_order(side, qty)
            r.step()
        self.assertEqual(r.get_position(), dict(quantity=-2, average_price=90, realized_pnl=-55))
        r.place_order("BUY", 2)
        r.step()
        self.assertEqual(r.get_position(), dict(quantity=0, average_price=0, realized_pnl=-77))
        r.reset()
        self.assertFalse(r.get_orderbook())
        self.assertFalse(r.get_tradebook())
        self.assertEqual(r.get_position()["realized_pnl"], 0)

    def test_day_expiry_and_gtc(self):
        data = bars().iloc[:3].copy()
        data["timestamp"] = pd.to_datetime(["2026-01-05 15:28", "2026-01-05 15:29", "2026-01-06 09:15"])
        self.bt.prepare_backtest_data(data)
        r = self.bt.replay_candles()
        r.step()
        order = r.place_order("BUY", 1, "LIMIT", price=85)
        r.step()
        self.assertEqual(r.get_order_status(order), "EXPIRED")
        with self.assertRaises(ValidationError):
            r.place_order("BUY", 1)
        gtc = r.place_order("BUY", 1, validity="GTC")
        r.step()
        self.assertEqual(r.get_execution_price(gtc), 110)

    def test_auto_signals_and_batch_parity(self):
        self.bt.set_entry_conditions(("close", ">", 100))
        self.bt.set_exit_conditions(("close", "<", 100))
        with patch("socket.socket.connect", side_effect=AssertionError("Unexpected network")):
            result = self.bt.run_backtest(execute_orders=True, quantity=3)
        self.assertEqual(result.POSITION_QTY.tolist(), [0, 3, 3, 3, 0, 0])
        self.assertEqual(result.REALIZED_PNL.iloc[-1], Decimal("-36"))
        self.assertEqual(len(result.attrs["trades"]), 2)
        self.assertEqual(self.bt.cash, 100000)
        replay = self.bt.replay_candles(execute_orders=True, quantity=3)
        for row in replay:
            self.assertEqual(row.POSITION_QTY, replay.get_position()["quantity"])
        pd.testing.assert_frame_equal(result, replay.history())
        self.assertNotIn("POSITION_QTY", self.bt.run_backtest())

    def test_callback_and_conflict(self):
        self.bt.register_strategy("callback", lambda h: "BUY" if len(h) == 1 else "SELL")
        result = self.bt.run_backtest(execute_orders=True)
        self.assertEqual(result.POSITION_QTY.tolist(), [0, 1, 0, 0, 0, 0])
        self.bt.register_strategy("conflict")
        self.bt.set_entry_conditions(("close", ">", 0))
        self.bt.set_exit_conditions(("close", ">", 0))
        self.assertFalse(self.bt.run_backtest(execute_orders=True).attrs["orders"])

    def test_validation_and_warmup(self):
        with self.assertRaises(ValidationError):
            self.bt.replay_candles(execute_orders=True)
        for params in (dict(quantity=True), dict(quantity=0), dict(quantity=1.5),
                       dict(quantity=1, order_type="LIMIT"), dict(quantity=1, price=5),
                       dict(quantity=1, order_type="STOP_LIMIT", trigger_price=100, price=90),
                       dict(quantity=1, order_type="STOPLOSS", trigger_price=float("nan"))):
            with self.assertRaises(ValidationError):
                self.r.place_order("BUY", **params)
        self.bt.prepare_backtest_data(bars(), warmup_bars=1)
        replay = self.bt.replay_candles()
        with self.assertRaises(ValidationError):
            replay.place_order("BUY", 1)
        replay.step()
        with self.assertRaises(ValidationError):
            replay.place_order("BUY", 1)

    def test_positional_daily_fill_at_actual_open(self):
        data = bars().iloc[:3].copy()
        data["timestamp"] = pd.date_range("2026-01-05", periods=3)
        self.bt.prepare_backtest_data(data, "DAY")
        self.bt.set_entry_conditions(("close", ">", 0))
        self.assertFalse(self.bt.run_backtest(execute_orders=True).attrs["trades"])
        self.bt.configure_backtest(mode="POSITIONAL")
        result = self.bt.run_backtest(execute_orders=True)
        trade, = result.attrs["trades"]
        self.assertEqual(trade["filled_at"], pd.Timestamp("2026-01-06 09:15"))
        self.assertEqual(trade["execution_price"], 102)

    def test_partial_session_no_day_carryover(self):
        data = bars().iloc[:2].copy()
        data["timestamp"] = pd.to_datetime(["2026-01-05 10:00", "2026-01-06 09:15"])
        self.bt.prepare_backtest_data(data, strict=False)
        replay = self.bt.replay_candles()
        replay.step()
        pending = replay.place_order("BUY", 1)
        replay.step()
        self.assertEqual(replay.get_order_status(pending), "EXPIRED")
        self.assertFalse(replay.get_tradebook())

    def test_trigger_without_reusing_earlier_low(self):
        r = self.bt.replay_candles(limit_fill="THROUGH")
        r.step()
        key = r.place_order("BUY", 1, "STOP_LIMIT", trigger_price=104, price=104)
        r.step()
        self.assertTrue(r.get_order_details(key)["triggered"])
        self.assertIsNone(r.get_execution_price(key))
        r.step()
        self.assertIsNone(r.get_execution_price(key))
        r.step()
        self.assertEqual(r.get_execution_price(key), 99)
