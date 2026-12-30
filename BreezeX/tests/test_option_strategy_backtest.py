from datetime import date
from unittest import TestCase

from breezex import BacktestEngine, OptionStrategyEngine, ValidationError
from checks.check_backtest_multileg import bars


class HistoricalStrategyTests(TestCase):
    def setUp(self):
        self.builder = OptionStrategyEngine()
        self.plan = self.builder.vertical_spread("DEMO", strikes=[100, 110], expiry="2026-01-27")
        self.frames = {"long_call": bars([9, 10, 13, 15]), "short_call": bars([4, 5, 6, 7])}
        self.engine = BacktestEngine(mode="POSITIONAL", brokerage=1)
        self.engine.set_entry_conditions(("net_premium", "==", 5))
        self.settings = dict(lot_size=25, margins={"short_call": 500})

    def test_expiry_fills_and_report(self):
        result = self.plan.backtest(self.engine, self.frames, **self.settings)
        self.assertEqual(result.net_premium.tolist(), [5, 5, 7, 8])
        self.assertEqual(result.long_call_qty.tolist(), [0, 25, 25, 0])
        self.assertEqual(result.short_call_qty.iloc[1], -25)
        self.assertEqual(result.NET_PNL.iloc[-1], 71)
        self.assertEqual(result.EXIT_REASON.iloc[-1], "EXPIRY")
        self.assertEqual(result.attrs["option_strategy"], self.plan.to_dict())
        self.assertTrue(result.attrs["contracts"]["long_call"]["is_index"])
        self.assertNotIn("net_premium", self.frames["long_call"])
        self.assertTrue(self.engine.get_backtest_report(result))

    def test_ratio_and_historical_expiry(self):
        plan = self.builder.ratio_spread("DEMO", strikes=[100, 110])
        self.engine.set_entry_conditions(("net_premium", "==", 1))
        result = self.engine.run_option_strategy_backtest(
            plan, self.frames, expiry=date(2026, 1, 27), **self.settings)
        self.assertEqual(result.net_premium.tolist(), [1, 0, 1, 1])
        self.assertEqual(result.short_call_qty.iloc[1], -50)
        self.assertEqual(result.NET_PNL.iloc[-1], 21)

    def test_underlying_signal_and_next_open(self):
        self.engine.set_entry_conditions(("close", "==", 100))
        self.engine.set_exit_conditions(("close", "==", 101))
        result = self.plan.backtest(self.engine, self.frames, signal_data=bars([100, 101, 102, 103]),
                                    **self.settings)
        self.assertEqual(result.EXIT_REASON.iloc[2], "SIGNAL")
        self.assertEqual(result.NET_PNL.iloc[-1], 46)

    def test_target_and_margin(self):
        result = self.plan.backtest(self.engine, self.frames, target=50, **self.settings)
        self.assertEqual(result.EXIT_REASON.iloc[-1], "BASKET_TARGET")
        self.assertEqual(result.attrs["trades"][-1]["fill_phase"], "OPEN")
        with self.assertRaises(ValidationError):
            self.plan.backtest(self.engine, self.frames, lot_size=25)

    def test_contract_validation(self):
        for plan, settings in (
            (self.plan, dict(expiry="2026-02-24")),
            (self.builder.vertical_spread("DEMO", strikes=[100, 110]), {}),
            (self.builder.vertical_spread("DEMO"), dict(expiry="2026-01-27")),
        ):
            with self.assertRaises(ValidationError):
                plan.backtest(self.engine, self.frames, **settings, **self.settings)

    def test_missing_and_misaligned_frames(self):
        for frames in ({"long_call": self.frames["long_call"]},
                       dict(self.frames, short_call=self.frames["short_call"].iloc[1:])):
            with self.assertRaises(ValidationError):
                self.plan.backtest(self.engine, frames, **self.settings)

    def test_short_straddle_stop_gap(self):
        plan = self.builder.straddle("DEMO", strike=100, direction="SHORT")
        candles = {"call": bars([9, 10, 13, 20]), "put": bars([4, 5, 4, 2])}
        self.engine.set_entry_conditions(("net_premium", "==", -13))
        result = plan.backtest(self.engine, candles, expiry="2026-01-27", lot_size=25,
                               margins={"call": 500, "put": 500}, stop_loss=50)
        self.assertEqual(result.EXIT_REASON.iloc[-1], "BASKET_STOPLOSS")
        self.assertEqual(result.NET_PNL.iloc[-1], -179)
