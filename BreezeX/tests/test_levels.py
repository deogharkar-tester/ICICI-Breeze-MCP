from unittest import TestCase

import pandas as pd

from breezex import IndicatorEngine, ValidationError


class LevelTests(TestCase):
    def setUp(self):
        self.ta = IndicatorEngine()
        self.bars = pd.DataFrame({
            "High": [10, 11, 15, 12, 11, 10, 12, 14, 11, 10],
            "Low": [7, 8, 9, 7, 6, 4, 8, 9, 6, 5],
        }, index=pd.date_range("2026-01-01", periods=10))
        self.spec = dict(swing_high=True, swing_low=True, get_support_resistance=True)

    def test_confirmation_and_updates(self):
        highs = self.ta.swing_high(self.bars)
        lows = self.ta.swing_low(self.bars)
        self.assertEqual(highs.dropna().to_dict(), {self.bars.index[4]: 15, self.bars.index[9]: 14})
        self.assertEqual(lows.dropna().to_dict(), {self.bars.index[7]: 4})
        levels = self.ta.get_support_resistance(self.bars)
        self.assertEqual(levels.SUPPORT.dropna().tolist(), [4] * 3)
        self.assertEqual(levels.RESISTANCE.dropna().tolist(), [15] * 5 + [14])
        pd.testing.assert_series_equal(levels.SUPPORT, self.ta.get_support(self.bars), check_names=False)
        pd.testing.assert_series_equal(levels.RESISTANCE, self.ta.get_resistance(self.bars), check_names=False)

    def test_asymmetric_and_ties(self):
        self.assertEqual(self.ta.swing_high(self.bars, 2, 1).first_valid_index(), self.bars.index[3])
        self.assertEqual(self.ta.swing_low(self.bars, 1, 3).first_valid_index(), self.bars.index[8])
        self.bars.iloc[3, 0] = 15
        self.bars.iloc[4, 1] = 4
        levels = self.ta.get_support_resistance(self.bars.iloc[:9])
        self.assertTrue(levels.isna().all().all())

    def test_gap_clears_both_and_restarts(self):
        data = pd.concat([self.bars, self.bars], ignore_index=True).astype(float)
        data.loc[9, "Low"] = None
        levels = self.ta.get_support_resistance(data)
        self.assertEqual(levels.iloc[8].tolist(), [4, 15])
        self.assertTrue(levels.iloc[9:14].isna().all().all())
        self.assertEqual(levels.iloc[14].RESISTANCE, 15)
        self.assertEqual(levels.iloc[17].SUPPORT, 4)

    def test_completed_only(self):
        data = self.bars.assign(is_closed=True)
        data.iloc[4, 2] = False
        result = self.ta.calculate_indicators(data, self.spec, completed_only=True)
        self.assertTrue(result.iloc[4, 3:].isna().all())
        self.assertEqual(result.SWING_HIGH.first_valid_index(), data.index[5])
        self.assertEqual(result.RESISTANCE.iloc[5], 15)

    def test_no_lookahead_and_empty(self):
        original = self.bars.copy()
        full = self.ta.calculate_indicators(self.bars, self.spec)
        for n in range(len(full)):
            prefix = self.ta.calculate_indicators(self.bars.iloc[:n], self.spec)
            pd.testing.assert_frame_equal(prefix, full.iloc[:n])
        pd.testing.assert_frame_equal(original, self.bars)

    def test_validation(self):
        for bad in (0, -1, True, 1.5):
            with self.assertRaises(ValidationError):
                self.ta.swing_high(self.bars, left=bad)
            with self.assertRaises(ValidationError):
                self.ta.get_support(self.bars, right=bad)
        for data in (self.bars.assign(Low=99), self.bars.drop(columns="High")):
            with self.assertRaises(ValidationError):
                self.ta.get_support_resistance(data)
        self.assertTrue(self.ta.swing_low(self.bars, right=10**50).isna().all())
