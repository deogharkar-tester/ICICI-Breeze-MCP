import unittest

import pandas as pd

from breezex import IndicatorEngine
from breezex.exceptions import ValidationError


class AdvancedTests(unittest.TestCase):
    def setUp(self):
        self.ta = IndicatorEngine()
        close = pd.Series(range(100, 180), dtype=float)
        self.data = pd.DataFrame(dict(high=close+2, low=close-2, close=close))
        self.spec = dict(ichimoku=True, donchian_channel=[3], pivot_points=True)

    def test_cloud(self):
        result = self.ta.ichimoku(self.data)
        self.assertEqual([result[c].first_valid_index() for c in result], [8, 25, 51, 77, 0])
        self.assertEqual(result.iloc[77].tolist(), [173, 164.5, 142.75, 125.5, 177])
        self.assertEqual(self.ta.ichimoku(self.data, 1, 2, 3, 1).iloc[3].tolist(),
                         [103, 102.5, 101.75, 101, 103])

    def test_channel(self):
        bars = self.data.drop(columns="close")
        bars.loc[1, "high"] = 120
        result = self.ta.donchian_channel(bars, 3)
        self.assertTrue(result.iloc[:2].isna().all().all())
        self.assertEqual(result.iloc[2].tolist(), [120, 109, 98])
        self.assertEqual(result.iloc[4].tolist(), [106, 103, 100])

    def test_ist_pivots(self):
        bars = self.data.iloc[:4].copy()
        bars.index = pd.date_range("2026-12-25 18:28", periods=4, freq="min", tz="UTC")
        bars.iloc[1] = [104, 100, 101]
        levels = self.ta.pivot_points(bars)
        self.assertTrue(levels.iloc[:2].isna().all().all())
        for i in (2, 3):
            self.assertEqual(levels.iloc[i].tolist(), [101, 104, 98, 107, 95, 110, 92])
        bars.iloc[0, 0] = float("nan")
        self.assertTrue(self.ta.pivot_points(bars).isna().all().all())

    def test_untimed(self):
        result = self.ta.pivot_points(self.data)
        self.assertTrue(result.iloc[0].isna().all())
        self.assertEqual(result.iloc[1].tolist(), [100, 102, 98, 104, 96, 106, 94])

    def test_no_future_data(self):
        bars = self.data.copy()
        bars["timestamp"] = pd.date_range("2026-12-01", periods=len(bars), freq="6h")
        full = self.ta.calculate_indicators(bars, self.spec)
        for n in (1, 13, 79):
            pd.testing.assert_frame_equal(full.iloc[:n], self.ta.calculate_indicators(bars.iloc[:n], self.spec))

    def test_closed_and_empty(self):
        bars = self.data.assign(is_closed=self.data.index != 1)
        original = bars.copy()
        result = self.ta.calculate_indicators(bars, self.spec, completed_only=True)
        self.assertTrue(result.iloc[1, len(bars.columns):].isna().all())
        self.assertEqual(result.PIVOT.iloc[2], 100)
        self.assertEqual(result.DC_LOWER_3.first_valid_index(), 3)
        self.assertEqual(result.TENKAN.first_valid_index(), 9)
        pd.testing.assert_frame_equal(bars, original)
        bars["timestamp"] = pd.date_range("2026-01-01", periods=len(bars))
        self.assertTrue(self.ta.calculate_indicators(bars.iloc[:0], self.spec).empty)

    def test_validation(self):
        for key in ("conversion_period", "base_period", "span_b_period", "displacement"):
            with self.assertRaises(ValidationError):
                self.ta.ichimoku(self.data, **{key: False})
        for name in self.spec:
            with self.assertRaises(ValidationError):
                self.ta.calculate_indicator(self.data.assign(low=999), name)
