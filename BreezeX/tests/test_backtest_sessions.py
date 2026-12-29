from datetime import time
from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from breezex import BacktestEngine, ValidationError


def prepare(times, *, mode="INTRADAY", prices=None, tf=1, exchange="NSE", **settings):
    engine = BacktestEngine(mode=mode, **settings)
    prices = prices or [100 + i for i in range(len(times))]
    data = pd.DataFrame(dict(timestamp=pd.to_datetime(times), open=prices, close=prices,
                             high=prices, low=prices, enter=[True]+[False]*(len(times)-1)))
    engine.prepare_backtest_data(data, tf, exchange=exchange, strict=False)
    engine.set_entry_conditions("enter")
    return engine


def minutes(start, n):
    return pd.date_range("2026-01-05 " + start, periods=n, freq="min")


class SessionTests(TestCase):
    def setUp(self):
        self.enterContext(patch("breezex.trading_calendar._now",
                                return_value=pd.Timestamp("2026-12-31 17:00", tz="Asia/Kolkata")))

    def test_default_intraday_with_costs(self):
        bt = prepare(minutes("15:27", 3), prices=[100, 100, 110], slippage=1, brokerage=2)
        result = bt.run_backtest(execute_orders=True, quantity=10)
        self.assertEqual(result.POSITION_QTY.tolist(), [0, 10, 0])
        self.assertEqual(result.EXIT_REASON.iloc[-1], "SQUARE_OFF")
        self.assertEqual(result.NET_PNL.iloc[-1], 75)
        self.assertEqual(result.MARGIN_USED.iloc[-1], 0)
        trade = result.attrs["trades"][-1]
        self.assertEqual(trade["execution_price"], Decimal("108.9"))
        self.assertEqual(trade["fill_phase"], "CLOSE")
        self.assertEqual(trade["filled_at"], pd.Timestamp("2026-01-05 15:30"))

    def test_entry_window_and_cutoff(self):
        bt = prepare(minutes("09:15", 7))
        bt.set_entry_conditions(("open", ">", 0))
        bt.set_trading_session(entry_start="09:17", entry_end="09:19", squareoff_time="09:20")
        result = bt.run_backtest(execute_orders=True)
        self.assertEqual(result.POSITION_QTY.tolist(), [0, 0, 1, 1, 0, 0, 0])
        self.assertEqual(result.attrs["orders"][0]["status"], "REJECTED")
        self.assertEqual(result.EXIT_REASON.iloc[4], "SQUARE_OFF")
        r = bt.replay_candles()
        for _ in range(4):
            r.step()
        order = r.place_order("SELL", 2)
        r.step()
        self.assertEqual(r.get_order_status(order), "REJECTED")

    def test_exit_window_and_protection(self):
        bt = prepare(minutes("09:15", 5))
        bt.set_trading_session(exit_start="09:18", exit_end="09:19")
        bt.set_exit_conditions(("enter", "==", False))
        result = bt.run_backtest(execute_orders=True)
        self.assertEqual(result.POSITION_QTY.tolist(), [0, 1, 1, 0, 0])
        bt.set_target(points=1)
        result = bt.run_backtest(execute_orders=True)
        self.assertEqual(result.EXIT_REASON.iloc[2], "TARGET")

    def test_overnight_stop_gap(self):
        bt = prepare(["2026-01-23 15:28", "2026-01-23 15:29", "2026-01-27 09:15"],
                     mode="POSITIONAL", prices=[100, 100, 80])
        bt.set_stoploss(points=5)
        result = bt.run_backtest(execute_orders=True)
        self.assertEqual(result.POSITION_QTY.tolist(), [0, 1, 0])
        self.assertEqual(result.EXIT_REASON.iloc[-1], "STOPLOSS")
        self.assertEqual(result.NET_PNL.iloc[-1], -20)

    def test_swing_holiday_and_holding_sessions(self):
        bt = prepare(["2026-01-22", "2026-01-23", "2026-01-27", "2026-01-28"],
                     mode="swing", tf="DAY")
        bt.set_trading_session(max_holding_days=2)
        result = bt.run_backtest(execute_orders=True)
        self.assertEqual(result.POSITION_QTY.tolist(), [0, 1, 0, 0])
        self.assertEqual(result.EXIT_REASON.iloc[2], "MAX_HOLDING_DAYS")
        self.assertEqual(result.attrs["trades"][-1]["filled_at"], pd.Timestamp("2026-01-27 15:30"))

    def test_missing_close_exits_next_observed_open(self):
        bt = prepare(["2026-01-05 12:00", "2026-01-05 12:01", "2026-01-06 09:15"],
                     prices=[100, 100, 90])
        r = bt.replay_candles(execute_orders=True)
        r.step()
        r.step()
        self.assertEqual(r.get_position()["quantity"], 1)
        r.step()
        exit_trade = r.get_tradebook()[-1]
        self.assertTrue(exit_trade["delayed_exit"])
        self.assertEqual(exit_trade["filled_at"], pd.Timestamp("2026-01-06 09:15"))
        self.assertEqual(r.get_position()["realized_pnl"], -10)

    def test_max_bars_short_and_reset(self):
        bt = prepare(minutes("09:15", 6), mode="POSITIONAL")
        bt.set_trading_session(max_holding_bars=2)
        r = bt.replay_candles()
        r.step()
        r.place_order("SELL", 4)
        r.step()
        r.place_order("BUY", 1)
        r.step()
        self.assertEqual(r.get_tradebook()[-1]["exit_reason"], "MAX_HOLDING_BARS")
        self.assertEqual(r.get_tradebook()[-1]["quantity"], 3)
        self.assertEqual(r.get_position()["quantity"], 0)
        r.reset()
        self.assertEqual(r.get_tradebook(), [])

    def test_settlement_snapshot_and_cancellation(self):
        bt = prepare(minutes("09:15", 4), mode="POSITIONAL")
        first = bt.replay_candles(execute_orders=True)
        bt.set_trading_session(settle_at_end=True)
        list(first)
        self.assertEqual(first.get_position()["quantity"], 1)
        result = bt.run_backtest(execute_orders=True)
        self.assertEqual(result.EXIT_REASON.iloc[-1], "END_OF_BACKTEST")
        replay = bt.replay_candles(execute_orders=True)
        list(replay)
        pd.testing.assert_frame_equal(result, replay.history())
        r = bt.replay_candles()
        r.step()
        key = r.place_order("BUY", 1, "LIMIT", price=1, validity="GTC")
        list(r)
        self.assertEqual(r.get_order_status(key), "CANCELLED")
        with self.assertRaises(ValidationError):
            r.place_order("BUY", 1)

    def test_special_and_derivative_sessions(self):
        for date, start, exchange in [("2026-11-08", "15:27", "NSE"), ("2026-12-22", "15:42", "NFO")]:
            engine = prepare(pd.date_range(f"{date} {start}", periods=3, freq="min"), exchange=exchange)
            result = engine.run_backtest(execute_orders=True)
            self.assertEqual(result.EXIT_REASON.iloc[-1], "SQUARE_OFF")

    def test_earlier_protection_wins_and_only_one_close(self):
        bt = prepare(minutes("15:27", 3), prices=[100, 100, 80])
        bt.set_stoploss(points=5)
        bt.set_trading_session(settle_at_end=True, max_holding_bars=2)
        result = bt.run_backtest(execute_orders=True)
        self.assertEqual(result.EXIT_REASON.iloc[-1], "STOPLOSS")
        self.assertEqual(len(result.attrs["trades"]), 2)

    def test_settings_validation(self):
        bt = prepare(minutes("09:15", 2))
        bt.set_trading_session(entry_start=time(9, 18))
        for options in (dict(entry_start="24:00"), dict(entry_start="09:18", entry_end="09:17"),
                        dict(exit_start="10:00", exit_end="09:55"), dict(max_holding_days=True),
                        dict(entry_start="12:30", squareoff_time="12:30"), dict(max_holding_bars=0),
                        dict(settle_at_end=1)):
            with self.assertRaises(ValidationError):
                bt.set_trading_session(**options)
        self.assertEqual(bt.get_trading_session()["entry_start"], time(9, 18))
