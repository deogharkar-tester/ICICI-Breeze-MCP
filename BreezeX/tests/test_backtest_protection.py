from decimal import Decimal
from unittest import TestCase

import pandas as pd

from breezex import BacktestEngine, ValidationError


def candles(*rows):
    frame = pd.DataFrame([(100, 102, 98), *rows], columns=["open", "high", "low"])
    frame["close"] = frame.open
    frame["timestamp"] = pd.date_range("2026-01-05 09:15", periods=len(frame), freq="min")
    return frame


class ProtectionTests(TestCase):
    def setUp(self):
        self.bt = BacktestEngine()

    def enter(self, *rows, side="BUY", **options):
        self.bt.prepare_backtest_data(candles(*rows))
        r = self.bt.replay_candles(**options)
        r.step()
        r.place_order(side, 2)
        r.step()
        return r

    def test_same_bar_policy(self):
        self.bt.set_stoploss(points=5)
        self.bt.set_target(points=8)
        for policy, reason, price in [("STOP_FIRST", "STOPLOSS", 95), ("TARGET_FIRST", "TARGET", 108)]:
            self.bt.set_exit_policy(same_bar=policy)
            r = self.enter((100, 110, 90))
            entry, exit_order = r.get_tradebook()
            self.assertEqual(exit_order["exit_reason"], reason)
            self.assertEqual(exit_order["execution_price"], price)
            self.assertEqual(exit_order["fill_phase"], "INTRABAR")
            self.assertEqual(r.get_position()["realized_pnl"], 2*(price-100))
            self.assertIsNone(r.get_exit_levels()["stoploss"])

    def test_percent_and_short_gap(self):
        self.bt.set_stoploss(percent=5)
        self.bt.set_target(percent=10)
        r = self.enter((200, 202, 199), (220, 225, 170), side="SELL")
        self.assertEqual(r.get_exit_levels()["stoploss"], 210)
        self.assertEqual(r.get_exit_levels()["target"], 180)
        r.step()
        trade = r.get_tradebook()[-1]
        self.assertEqual(trade["transaction_type"], "BUY")
        self.assertEqual(trade["execution_price"], 220)
        self.assertEqual(trade["fill_phase"], "OPEN")
        self.assertEqual(r.get_position()["realized_pnl"], -40)

    def test_target_gap_precedes_stop(self):
        self.bt.set_stoploss(points=5)
        self.bt.set_target(risk_reward=2)
        r = self.enter((100, 103, 97), (115, 116, 80))
        self.assertEqual(r.get_exit_levels()["target"], 110)
        r.step()
        self.assertEqual(r.get_tradebook()[-1]["execution_price"], 115)
        self.assertEqual(r.get_tradebook()[-1]["exit_reason"], "TARGET")

    def test_atr_prior_candle_and_warmup(self):
        self.bt.set_stoploss(atr_period=2, atr_multiplier=2)
        self.bt.set_target(risk_reward=1.5)
        r = self.enter((100, 103, 97), (105, 115, 96))
        self.assertEqual(r.get_orderbook()[0]["status"], "REJECTED")
        self.assertEqual(r.get_position()["quantity"], 0)
        r.place_order("BUY", 1)
        r.step()
        # The two completed ranges were 4 and 6. The fill candle range is 19.
        self.assertEqual(r.get_exit_levels()["stoploss"], 95)
        self.assertEqual(r.get_exit_levels()["target"], 120)

    def test_trail_no_retroactive_exit(self):
        self.bt.set_trailing_stoploss(points=5)
        r = self.enter((100, 110, 96), (108, 109, 106), (103, 107, 101))
        self.assertEqual(r.get_exit_levels()["stoploss"], 105)
        self.assertEqual(r.get_position()["quantity"], 2)
        r.step()
        self.assertEqual(r.get_exit_levels()["stoploss"], 105)
        r.step()
        self.assertEqual(r.get_tradebook()[-1]["execution_price"], 103)
        self.assertEqual(r.get_tradebook()[-1]["exit_reason"], "TRAILING_STOPLOSS")

    def test_short_trail_and_reduction(self):
        self.bt.set_trailing_stoploss(percent=5)
        r = self.enter((100, 103, 90), (91, 94, 91), (92, 95, 89), side="SELL")
        self.assertEqual(r.get_exit_levels()["stoploss"], Decimal("94.5"))
        r.place_order("BUY", 1)
        r.step()
        self.assertEqual(r.get_exit_levels()["stoploss"], Decimal("94.5"))
        r.step()
        self.assertEqual(r.get_tradebook()[-1]["quantity"], 1)
        self.assertEqual(r.get_position()["quantity"], 0)

    def test_breakeven_and_cancel_redundant_close(self):
        self.bt.set_stoploss(points=8)
        self.bt.set_breakeven(percent=4)
        r = self.enter((100, 104, 99), (101, 106, 98))
        self.assertEqual(r.get_exit_levels()["stoploss"], 100)
        pending = r.place_order("SELL", 2, "LIMIT", price=105)
        r.step()
        self.assertEqual(r.get_order_status(pending), "CANCELLED")
        self.assertEqual(r.get_tradebook()[-1]["exit_reason"], "BREAKEVEN")
        self.assertEqual(r.get_position()["realized_pnl"], 0)

    def test_intrabar_entry_does_not_use_previous_extreme(self):
        self.bt.set_target(points=3)
        self.bt.prepare_backtest_data(candles((105, 110, 98), (101, 103, 100)))
        r = self.bt.replay_candles()
        r.step()
        r.place_order("BUY", 1, "LIMIT", price=100)
        r.step()
        self.assertEqual(len(r.get_tradebook()), 1)
        r.step()
        self.assertEqual(r.get_tradebook()[-1]["execution_price"], 103)

    def test_through_limit_and_short_breakeven(self):
        self.bt.set_breakeven(points=4)
        self.bt.set_target(points=5)
        r = self.enter((100, 102, 95), (99, 100, 98), side="SELL", limit_fill="THROUGH")
        self.assertEqual(r.get_exit_levels()["stoploss"], 100)
        r.step()
        self.assertEqual(r.get_tradebook()[-1]["exit_reason"], "BREAKEVEN")

    def test_auto_snapshot_and_reset(self):
        self.bt.prepare_backtest_data(candles((100, 103, 99), (99, 100, 92)))
        self.bt.set_entry_conditions(("high", "==", 102))
        self.bt.set_stoploss(points=4)
        self.bt.set_target(points=6)
        replay = self.bt.replay_candles(execute_orders=True)
        result = self.bt.run_backtest(execute_orders=True)
        self.bt.clear_exit_rules()
        list(replay)
        pd.testing.assert_frame_equal(replay.history(), result)
        self.assertEqual(result.EXIT_REASON.iloc[2], "STOPLOSS")
        self.assertEqual(result.REALIZED_PNL.iloc[-1], -4)
        replay.reset()
        self.assertIsNone(replay.get_exit_levels()["target"])
        self.assertFalse(replay.get_tradebook())
        self.assertNotIn("STOPLOSS", self.bt.run_backtest(execute_orders=True))

    def test_invalid_settings(self):
        for fn, kwargs in [(self.bt.set_stoploss, dict(points=1, percent=2)),
                           (self.bt.set_stoploss, dict(atr_multiplier=2, atr_period=False)),
                           (self.bt.set_target, dict(risk_reward=2)),
                           (self.bt.set_target, dict(percent=100)),
                           (self.bt.set_breakeven, dict(points=-1)),
                           (self.bt.set_exit_policy, dict(same_bar="random")),
                           (self.bt.set_trailing_stoploss, dict(points=True))]:
            with self.assertRaises(ValidationError):
                fn(**kwargs)
        self.bt.set_trailing_stoploss(points=110)
        r = self.enter((100, 105, 95))
        self.assertEqual(r.get_order_status("SIM-1"), "REJECTED")
