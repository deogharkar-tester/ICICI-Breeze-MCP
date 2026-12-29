from unittest import TestCase

import pandas as pd

from breezex import IndicatorEngine, ValidationError


class CrossoverTests(TestCase):
    def setUp(self):
        self.ta = IndicatorEngine()
        self.bars = pd.DataFrame({"Fast": [2, 2, 3, 4, 4, 3, 1],
                                  "Slow": [3, 2, 2, 3, 4, 4, 4]}, index=range(10, 17))

    def test_equality_and_persistence(self):
        up = self.ta.crossover(self.bars, "fast", "SLOW")
        down = self.ta.crossunder(self.bars, "fast", "slow")
        self.assertEqual(up.tolist(), [pd.NA, False, True, False, False, False, False])
        self.assertEqual(down.tolist(), [pd.NA, False, False, False, False, True, False])
        self.assertEqual(str(up.dtype), "boolean")
        self.assertTrue(up.index.equals(self.bars.index))

    def test_threshold(self):
        self.assertEqual(self.ta.crossover(self.bars, "fast", 2).tolist(),
                         [pd.NA, False, True, False, False, False, False])
        self.assertEqual(self.ta.crossunder(self.bars, "fast", 3.5).tolist(),
                         [pd.NA, False, False, False, False, True, False])

    def test_moving_reference_and_gaps(self):
        bars = pd.DataFrame({"a": [2, 2, 2, 2, None, 2, 2], "b": [3, 1, None, 3, 1, 1, 3]})
        self.assertEqual(self.ta.crossover(bars, "a", "b").tolist(),
                         [pd.NA, True, pd.NA, pd.NA, pd.NA, pd.NA, False])
        self.assertTrue(self.ta.crossunder(bars, "a", "b").iloc[-1])

    def test_batch_and_closed(self):
        bars = self.bars.assign(is_closed=[True, True, False, True, True, True, False])
        original = bars.copy()
        params = dict(left="fast", right="slow")
        result = self.ta.calculate_indicators(bars, dict(crossover=params, crossunder=params),
                                              completed_only=True)
        self.assertEqual(result.CROSSOVER.tolist(), [pd.NA, False, pd.NA, True, False, False, pd.NA])
        self.assertEqual(result.CROSSUNDER.tolist(), [pd.NA, False, pd.NA, False, False, True, pd.NA])
        pd.testing.assert_frame_equal(bars, original)

    def test_prefix_and_empty(self):
        for method in (self.ta.crossover, self.ta.crossunder):
            full = method(self.bars, "fast", "slow")
            for n in (0, 3, 6):
                pd.testing.assert_series_equal(full.iloc[:n], method(self.bars.iloc[:n], "fast", "slow"))

    def test_validation(self):
        for right in ("missing", True, float("inf"), float("nan"), None, [], 10**400):
            with self.assertRaises(ValidationError):
                self.ta.crossover(self.bars, "fast", right)
