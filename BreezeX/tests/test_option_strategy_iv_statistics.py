from decimal import Decimal
from unittest import TestCase

import pandas as pd

from breezex import BreezeX, OptionStrategyEngine, ValidationError


class IVStatisticsTests(TestCase):
    def setUp(self):
        self.engine = OptionStrategyEngine()
        self.history = [.12, .14, .16, .18, .32]

    def test_access_and_example(self):
        for source in (BreezeX, self.engine, self.engine.straddle("NIFTY")):
            self.assertEqual(source.get_iv_rank(self.history, current_iv=.20), 40)
            self.assertEqual(source.get_iv_percentile(self.history, current_iv=.20), 80)

    def test_last_observation_not_in_reference_window(self):
        history = self.history + [.20]
        self.assertEqual(self.engine.get_iv_rank(iter(history)), 40)
        self.assertEqual(self.engine.get_iv_percentile(history), 80)
        self.assertEqual(history, self.history + [.20])

    def test_ties_and_flat_history(self):
        self.assertEqual(self.engine.get_iv_percentile([.1, .2, .2, .3], .2), 25)
        self.assertEqual(self.engine.get_iv_percentile([.2, .2], .2), 0)
        with self.assertRaisesRegex(ValidationError, "flat"):
            self.engine.get_iv_rank([.2, .2], .2)

    def test_high_and_low(self):
        for iv, rank, percentile in ((.1, 0, 0), (.12, 0, 0), (.32, 100, 80), (.4, 100, 100)):
            self.assertEqual(self.engine.get_iv_rank(self.history, iv), rank)
            self.assertEqual(self.engine.get_iv_percentile(self.history, iv), percentile)

    def test_trailing_window(self):
        history = [.9] + [.1, .3] * 126
        self.assertEqual(self.engine.get_iv_rank(history, .2), 50)
        self.assertEqual(self.engine.get_iv_rank(history, .2, lookback=None), 12.5)
        self.assertEqual(self.engine.get_iv_percentile(history + [.2], lookback=2), 50)
        self.assertEqual(self.engine.get_iv_rank([None, .1, .3, .2], lookback=2), 50)

    def test_series_and_decimal(self):
        series = pd.Series(self.history, index=pd.date_range("2026-01-01", periods=5))
        self.assertEqual(self.engine.get_iv_rank(series, Decimal("0.20")), 40)
        self.assertEqual(self.engine.get_iv_percentile(series, Decimal("0.18")), 60)
        for bad in (series.iloc[::-1], pd.concat([series, series]), series.to_frame()):
            with self.assertRaises(ValidationError):
                self.engine.get_iv_rank(bad, .2)

    def test_invalid_windows(self):
        for fn in (self.engine.get_iv_rank, self.engine.get_iv_percentile):
            for history in ([], [.1], [.1, .2], None, "0.1", {.1, .2, .3}, {"iv": .3}):
                with self.assertRaises(ValidationError):
                    fn(history)
            for lookback in (True, 1, -5, 2.5):
                with self.assertRaises(ValidationError):
                    fn(self.history, .2, lookback=lookback)

    def test_explicit_missing_current_does_not_reuse_yesterday(self):
        for fn in (self.engine.get_iv_rank, self.engine.get_iv_percentile):
            with self.assertRaises(ValidationError):
                fn(self.history, current_iv=None)

    def test_missing_or_invalid_readings(self):
        for value in (None, pd.NA, float("nan"), float("inf"), False, 0, -.1, ".20"):
            for fn in (self.engine.get_iv_rank, self.engine.get_iv_percentile):
                with self.subTest(value=value), self.assertRaises(ValidationError):
                    fn([.12, value, .30], .25)
                with self.assertRaises(ValidationError):
                    fn([.12, .30, value])
