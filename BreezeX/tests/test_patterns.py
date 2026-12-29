from unittest import TestCase

import pandas as pd

from breezex import IndicatorEngine, ValidationError


def bars(*rows):
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"])


up = (10, 21, 9, 20)
down = (20, 21, 9, 10)
inverted = (10, 16, 10, 11)
cases = {
    "doji": [(10, 15, 5, 11)],
    "hammer": [up, down, (10, 11, 6, 11)],
    "inverted_hammer": [up, down, inverted],
    "shooting_star": [down, up, inverted],
    "bullish_engulfing": [down, (9, 21, 9, 20)],
    "bearish_engulfing": [up, (20, 20, 9, 9)],
    "morning_star": [down, (9, 10, 7, 8), (9, 18, 9, 17)],
    "evening_star": [up, (21, 23, 20, 22), (21, 21, 12, 13)],
    "marubozu": [(20, 20, 10, 10)],
    "inside_bar": [up, (12, 19, 10, 15)],
}


class PatternTests(TestCase):
    def setUp(self):
        self.ta = IndicatorEngine()

    def test_examples_and_alignment(self):
        for key, rows in cases.items():
            with self.subTest(key=key):
                data = bars(*rows)
                data.index = pd.date_range("2026-01-01", periods=len(data))
                result = getattr(self.ta, key)(data)
                self.assertTrue(result.iloc[-1])
                self.assertTrue(result.iloc[:-1].isna().all())
                self.assertEqual(str(result.dtype), "boolean")
                pd.testing.assert_series_equal(result, self.ta.detect_patterns(data)[key.upper()])

    def test_context(self):
        self.assertFalse(self.ta.shooting_star(bars(up, down, inverted)).iloc[-1])
        self.assertFalse(self.ta.inverted_hammer(bars(down, up, inverted)).iloc[-1])
        self.assertFalse(self.ta.hammer(bars(down, up, (10, 11, 6, 11))).iloc[-1])

    def test_boundaries(self):
        flat = bars(*[(10, 10, 10, 10)] * 3)
        self.assertFalse(self.ta.detect_patterns(flat).iloc[-1].any())
        self.assertFalse(self.ta.inside_bar(bars(up, (12, 21, 10, 15))).iloc[-1])
        self.assertFalse(self.ta.bullish_engulfing(bars(down, up)).iloc[-1])
        self.assertFalse(self.ta.bearish_engulfing(bars(up, down)).iloc[-1])
        self.assertFalse(self.ta.morning_star(bars(down, inverted, (10, 15, 10, 15))).iloc[-1])
        self.assertFalse(self.ta.evening_star(bars(up, inverted, down)).iloc[-1])

    def test_missing_and_closed(self):
        data = bars(up, down, inverted, (10, 16, 10, 11))
        data["is_complete"] = [True, True, False, True]
        result = self.ta.detect_patterns(data, completed_only=True)
        self.assertTrue(result.iloc[2].isna().all())
        self.assertTrue(result.INVERTED_HAMMER.iloc[3])
        data.loc[2, "Open"] = None
        result = self.ta.detect_patterns(data)
        self.assertTrue(result.iloc[2].isna().all())
        self.assertTrue(pd.isna(result.INSIDE_BAR.iloc[3]))
        self.assertTrue(pd.isna(result.HAMMER.iloc[3]))
        self.assertFalse(result.DOJI.iloc[3])

    def test_batch_empty_and_prefix(self):
        data = bars(up, down, inverted, up)
        before = data.copy()
        full = self.ta.detect_patterns(data)
        self.assertEqual(set(full), {key.upper() for key in cases})
        batch = self.ta.calculate_indicators(data, {"detect_patterns": True})
        pd.testing.assert_frame_equal(batch[full.columns], full)
        for n in (0, 1, 3):
            pd.testing.assert_frame_equal(self.ta.detect_patterns(data.iloc[:n]), full.iloc[:n])
        pd.testing.assert_frame_equal(data, before)

    def test_validation(self):
        for data in (bars(up).drop(columns="Open"), bars((8, 11, 9, 10)),
                     bars((9, 10, 8, 11)), bars((8, 7, 9, 10))):
            with self.assertRaises(ValidationError):
                self.ta.detect_patterns(data)
