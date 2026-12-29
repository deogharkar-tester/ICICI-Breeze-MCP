from unittest import TestCase

import pandas as pd

from breezex import IndicatorEngine, ValidationError


class PriceActionTests(TestCase):
    def setUp(self):
        self.ta = IndicatorEngine()
        self.data = pd.DataFrame({
            "High": [10, 11, 13, 15, 14, 11],
            "Low": [7, 8, 9, 10, 7, 5],
            "Close": [9, 10, 11, 14, 9, 6],
        }, index=pd.date_range("2026-01-01", periods=6))

    def test_prior_range_and_touches(self):
        result = self.ta.range_breakout(self.data, 2)
        self.assertEqual(result.RANGE_HIGH.dropna().tolist(), [11, 13, 15, 15])
        self.assertEqual(result.RANGE_LOW.dropna().tolist(), [7, 8, 9, 7])
        self.assertEqual(result.BREAKOUT.tolist(), [pd.NA, pd.NA, False, True, False, False])
        self.assertEqual(result.BREAKDOWN.tolist(), [pd.NA, pd.NA, False, False, False, True])
        pd.testing.assert_series_equal(result.BREAKOUT, self.ta.is_breakout(self.data, period=2),
                                       check_names=False)
        pd.testing.assert_series_equal(result.BREAKDOWN, self.ta.is_breakdown(self.data, period=2),
                                       check_names=False)
        self.assertTrue(self.ta.is_breakout(self.data).isna().all())

    def test_comparisons(self):
        data = pd.DataFrame(dict(high=[10, 12, 12, 9], low=[5, 3, 3, 6]))
        for func in (self.ta.higher_high, self.ta.lower_low):
            self.assertEqual(func(data).tolist(), [pd.NA, True, False, False])
            self.assertEqual(func(data, 2).tolist(), [pd.NA, pd.NA, True, False])
        for func in (self.ta.lower_high, self.ta.higher_low):
            self.assertEqual(func(data).tolist(), [pd.NA, False, False, True])

    def test_fixed_levels(self):
        data = self.data[["Close"]]
        self.assertEqual(self.ta.is_breakout(data, 10).tolist(),
                         [pd.NA, False, True, False, False, False])
        self.assertEqual(self.ta.is_breakdown(data, 10).tolist(),
                         [pd.NA, False, False, False, True, False])

    def test_prior_column_level(self):
        data = self.data.assign(Resistance=[None, 10, 20, 10, 8, 9])
        self.assertEqual(self.ta.is_breakout(data, "resistance").tolist(),
                         [pd.NA, pd.NA, True, False, False, False])
        self.assertEqual(self.ta.is_breakdown(data, "Resistance").tolist(),
                         [pd.NA, pd.NA, False, False, True, True])

    def test_gaps_and_completed(self):
        data = self.data.assign(is_closed=[True, True, False, True, True, True])
        result = self.ta.range_breakout(data, 2, completed_only=True)
        self.assertTrue(result.iloc[2].isna().all())
        self.assertEqual(result.RANGE_HIGH.iloc[3], 11)
        self.assertTrue(result.BREAKOUT.iloc[3])
        data["High"] = data.High.astype(float)
        data.iloc[2, 0] = None
        self.assertTrue(self.ta.range_breakout(data, 2).BREAKOUT.iloc[2:5].isna().all())
        self.assertTrue(self.ta.range_breakout(data, 2).BREAKDOWN.iloc[5])

    def test_batch_prefix_and_empty(self):
        spec = dict(range_breakout=[2], higher_high=True, lower_low=[2],
                    is_breakout={"level": 10}, is_breakdown=[2])
        original = self.data.copy()
        full = self.ta.calculate_indicators(self.data, spec)
        pd.testing.assert_series_equal(full.BREAKDOWN_2, full.IS_BREAKDOWN_2, check_names=False)
        for n in (0, 1, 3, 5):
            pd.testing.assert_frame_equal(full.iloc[:n], self.ta.calculate_indicators(self.data.iloc[:n], spec))
        pd.testing.assert_frame_equal(self.data, original)

    def test_invalid_parameters(self):
        for params in (dict(level=True), dict(level=float("inf")), dict(level="unknown"),
                       dict(period=0), dict(period=20, level=10)):
            with self.assertRaises(ValidationError):
                self.ta.is_breakdown(self.data, **params)
        with self.assertRaises(ValidationError):
            self.ta.range_breakout(self.data.assign(Close=99))
        with self.assertRaises(ValidationError):
            self.ta.is_breakout(self.data[["Close"]])
