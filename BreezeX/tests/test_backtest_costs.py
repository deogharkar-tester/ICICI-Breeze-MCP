from decimal import Decimal
from unittest import TestCase

import pandas as pd

from breezex import BacktestEngine, ValidationError


def engine(prices=(100, 100, 110), **settings):
    bt = BacktestEngine(**settings)
    bt.prepare_backtest_data(pd.DataFrame({
        "timestamp": pd.date_range("2026-01-05 09:15", periods=len(prices), freq="min"),
        "open": prices, "high": prices, "low": prices, "close": prices,
        "enter": [True] + [False]*(len(prices)-1),
    }))
    bt.set_entry_conditions("enter")
    bt.set_exit_conditions(("enter", "==", False))
    return bt


class BacktestCostsTests(TestCase):
    def test_component_rounding_and_net_balance(self):
        bt = engine(brokerage=10)
        bt.set_charge_schedule(exchange_pct=.02, sebi_pct=.001, stt_buy_pct=.01,
                               stt_sell_pct=.1, stamp_duty_pct=.01, gst_pct=18, other_charges=1)
        result = bt.run_backtest(execute_orders=True, quantity=100)
        buy, sell = result.attrs["trades"]
        self.assertEqual(buy["turnover"], 10000)
        self.assertEqual(buy["gst"], Decimal("2.18"))
        self.assertEqual(buy["stt"], 1)
        self.assertEqual(buy["stamp_duty"], 1)
        self.assertEqual(buy["total_charges"], Decimal("17.28"))
        self.assertEqual(sell["stamp_duty"], 0)
        self.assertEqual(sell["stt"], 11)
        self.assertEqual(sell["gst"], Decimal("2.22"))
        self.assertEqual(sell["total_charges"], Decimal("26.53"))
        self.assertEqual(result.NET_PNL.iloc[1], Decimal("-17.28"))
        self.assertEqual(result.GROSS_PNL.iloc[-1], 1000)
        self.assertEqual(result.attrs["costs"]["total_charges"], Decimal("43.81"))
        self.assertEqual(result.BALANCE.iloc[-1], Decimal("100956.19"))
        self.assertEqual(result.NET_PNL.iloc[-1], Decimal("956.19"))

    def test_adverse_execution_price_and_no_double_count(self):
        result = engine(slippage=1, brokerage=2).run_backtest(execute_orders=True, quantity=10)
        buy, sell = result.attrs["trades"]
        self.assertEqual(buy["execution_price"], 101)
        self.assertEqual(sell["execution_price"], Decimal("108.9"))
        self.assertEqual(result.SLIPPAGE_COST.iloc[-1], 21)
        self.assertEqual(result.REALIZED_PNL.iloc[-1], 79)
        self.assertEqual(result.NET_PNL.iloc[-1], 75)
        self.assertEqual(result.attrs["capital"]["balance"], 100075)

    def test_rate_selection_by_fill_date_and_snapshot(self):
        bt = engine(mode="POSITIONAL", brokerage=2)
        data = bt.backtest_data[["open", "high", "low", "close", "enter"]]
        data["timestamp"] = pd.date_range("2026-01-05", periods=3)
        bt.prepare_backtest_data(data, "DAY")
        bt.set_charge_schedule(effective_from="2026-01-07", brokerage=6, slippage=1)
        bt.set_charge_schedule(effective_from="2026-01-06", brokerage=4)
        bt.set_charge_schedule(effective_from="2026-01-06", brokerage=5)
        self.assertEqual(len(bt.get_charge_schedules()), 2)
        r = bt.replay_candles(execute_orders=True)
        bt.clear_charge_schedules()
        list(r)
        buy, sell = r.get_tradebook()
        self.assertEqual((buy["brokerage"], sell["brokerage"]), (5, 6))
        self.assertEqual(sell["execution_price"], Decimal("108.9"))
        self.assertEqual(bt.run_backtest(execute_orders=True).TOTAL_CHARGES.iloc[-1], 4)
        r.reset()
        self.assertEqual(r.get_cost_summary()["total_charges"], 0)
        self.assertEqual(r.get_capital_status()["balance"], 100000)

    def test_no_charges_on_unfilled_or_rejected_orders(self):
        bt = engine(initial_capital=100, brokerage=1)
        r = bt.replay_candles()
        r.step()
        cancelled = r.place_order("BUY", 1)
        r.cancel_order(cancelled)
        r.place_order("BUY", 1, "LIMIT", price=80)
        rejected = r.place_order("BUY", 1)
        r.step()
        self.assertEqual(r.get_order_status(rejected), "REJECTED")
        self.assertEqual(r.get_cost_summary()["total_charges"], 0)
        self.assertEqual(r.get_capital_status()["available_capital"], 100)

    def test_fee_aware_lot_sizing(self):
        bt = engine(initial_capital=10000, brokerage=20)
        bt.set_position_sizing(allocation_percent=100, lot_size=5)
        result = bt.run_backtest(execute_orders=True)
        self.assertEqual(result.POSITION_QTY.iloc[1], 95)
        self.assertEqual(result.AVAILABLE_CAPITAL.iloc[1], 480)
        bt.set_charge_schedule(brokerage=5000)
        self.assertEqual(bt.run_backtest(execute_orders=True).POSITION_QTY.iloc[1], 50)
        bt.set_charge_schedule(brokerage=10000)
        self.assertFalse(bt.run_backtest(execute_orders=True).attrs["trades"])

    def test_limits_and_short_positions(self):
        r = engine(slippage=2).replay_candles()
        r.step()
        sell = r.place_order("SELL", 1, "LIMIT", price=99)
        r.step()
        self.assertEqual(r.get_execution_price(sell), 99)
        buy = r.place_order("BUY", 1, "STOP_LIMIT", price=111, trigger_price=105)
        r.step()
        self.assertEqual(r.get_execution_price(buy), 111)
        self.assertEqual(r.get_cost_summary()["slippage_cost"], 2)
        self.assertEqual(r.get_cost_summary()["gross_pnl"], -12)

    def test_protective_stop_and_forced_loss(self):
        bt = engine((100, 100, 80), initial_capital=105, slippage=1, brokerage=3)
        bt.set_stoploss(points=5)
        bt.set_exit_conditions(None)
        result = bt.run_backtest(execute_orders=True)
        stop = result.attrs["trades"][-1]
        self.assertEqual(stop["exit_reason"], "STOPLOSS")
        self.assertEqual(stop["reference_price"], 80)
        self.assertEqual(stop["execution_price"], Decimal("79.2"))
        self.assertEqual(result.NET_PNL.iloc[-1], Decimal("-27.8"))

    def test_compounding_and_replay_parity(self):
        bt = engine((100, 100, 120, 100, 110), initial_capital=10000, brokerage=100)
        bt.set_exit_conditions(("enter", "==", False))
        # Alternate entry and exit on known candle closes.
        data = bt.backtest_data
        data["enter"] = [True, False, True, False, False]
        bt.prepare_backtest_data(data)
        bt.set_entry_conditions("enter")
        bt.set_position_sizing(allocation_percent=50, compound=True)
        result = bt.run_backtest(execute_orders=True)
        self.assertEqual(result.POSITION_QTY.tolist(), [0, 50, 0, 54, 0])
        r = bt.replay_candles(execute_orders=True)
        list(r)
        pd.testing.assert_frame_equal(result, r.history())
        self.assertEqual(result.attrs["costs"], r.get_cost_summary())

    def test_validation_and_defaults(self):
        bt = engine()
        for bad in (dict(effective_from="2026-02-30"), dict(effective_from=1),
                    dict(brokerage=-1), dict(stt_buy_pct=True), dict(gst_pct=101),
                    dict(exchange_pct="NaN"), dict(slippage=100), dict(other_charges=-1)):
            with self.assertRaises(ValidationError):
                bt.set_charge_schedule(**bad)
        self.assertEqual(bt.get_charge_schedules(), [])
        result = bt.run_backtest(execute_orders=True)
        self.assertEqual(result.NET_PNL.iloc[-1], 10)
        self.assertEqual(result.TOTAL_CHARGES.iloc[-1], 0)

    def test_zero_price_exit_charges_only_flat_fees(self):
        result = engine((100, 100, 0), brokerage=2).run_backtest(execute_orders=True)
        self.assertEqual(result.POSITION_QTY.iloc[-1], 0)
        self.assertEqual(result.NET_PNL.iloc[-1], -104)
        self.assertEqual(result.attrs["trades"][-1]["turnover"], 0)

    def test_future_schedule_never_used_before_start(self):
        bt = engine(brokerage=1)
        bt.set_charge_schedule(effective_from="2026-03-01", brokerage=50, gst_pct=18)
        self.assertEqual(bt.run_backtest(execute_orders=True).TOTAL_CHARGES.iloc[-1], 2)
