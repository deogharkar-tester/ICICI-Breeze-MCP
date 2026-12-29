from fractions import Fraction
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from breezex import BreezeX, IndicatorEngine, ValidationError

NAMES = ("SMA", "EMA", "WMA", "DEMA", "TEMA")


def reference(values, period):
    """Exact EMA via expanded geometric weights, without the production recurrence."""
    def ema(seq):
        decay = Fraction(period - 1, period + 1)
        seed = sum(seq[:period]) / period
        return [seed * decay ** (i - period + 1) + (1 - decay) * sum(
            seq[j] * decay ** (i - j) for j in range(period, i + 1))
                for i in range(period - 1, len(seq))]

    x = list(map(Fraction, values))
    windows = [x[i:i + period] for i in range(len(x) - period + 1)]
    first = ema(x)
    second = ema(first)
    third = ema(second)
    lag = period - 1
    return {
        "SMA": [sum(w) / period for w in windows],
        "EMA": first,
        "WMA": [sum(v * i for i, v in enumerate(w, 1)) / sum(range(1, period + 1)) for w in windows],
        "DEMA": [2 * a - b for a, b in zip(first[lag:], second)],
        "TEMA": [3 * a - 3 * b + c for a, b, c in zip(first[2 * lag:], second[lag:], third)],
    }


class MovingAverageTests(TestCase):
    def setUp(self):
        self.engine = IndicatorEngine()
        self.df = pd.DataFrame({"Close": [10, 13, 11, 12, 19, 17, 13, 9, 11, 16, 18, 14, 12, 21, 16]},
                               index=pd.date_range("2026-01-01", periods=15, tz="Asia/Kolkata"))

    def test_reference_and_warmup(self):
        for period in (1, 2, 3, 4, 5):
            for name, expected in reference(self.df.Close, period).items():
                with self.subTest(period=period, name=name):
                    actual = getattr(self.engine, name.lower())(self.df, period)
                    offset = len(actual) - len(expected)
                    self.assertTrue(actual.iloc[:offset].isna().all())
                    self.assertTrue(actual.index.identical(self.df.index))
                    self.assertEqual(actual.name, name)
                    for result, value in zip(actual.iloc[offset:], expected, strict=True):
                        self.assertAlmostEqual(result, float(value), places=11)

    def test_batch_direct_and_generic(self):
        original = self.df.copy()
        result = self.engine.calculate_indicators(self.df, {name: [2, 3] for name in NAMES})
        for name in NAMES:
            self.assertIn(name, self.engine.get_supported_indicators())
            generic = self.engine.calculate_indicator(self.df, name, period=3)
            pd.testing.assert_series_equal(result[name + "_3"], generic.rename(name + "_3"))
            pd.testing.assert_series_equal(generic, getattr(self.engine, name.lower())(self.df, 3))
        pd.testing.assert_frame_equal(self.df, original)

    def test_restart_after_gap(self):
        data = pd.DataFrame({"close": [50] * 8 + [None] + list(range(1, 9))})
        for name in NAMES:
            method = getattr(self.engine, name.lower())
            full = method(data, 3)
            self.assertTrue(pd.isna(full.iloc[8]))
            pd.testing.assert_series_equal(full.iloc[9:], method(data.iloc[9:], 3))

    def test_completed_only_and_no_lookahead(self):
        self.df["is_closed"] = True
        self.df.loc[self.df.index[[3, 14]], "is_closed"] = False
        for name in NAMES:
            method = getattr(self.engine, name.lower())
            actual = method(self.df, 3, completed_only=True)
            expected = method(self.df[self.df.is_closed], 3).reindex(self.df.index)
            pd.testing.assert_series_equal(actual, expected)
            pd.testing.assert_series_equal(method(self.df, 3).iloc[:10], method(self.df.iloc[:10], 3))

    def test_source_and_defaults(self):
        data = pd.DataFrame({"Open": ["5.5"] * 60})
        for name in NAMES:
            method = getattr(self.engine, name.lower())
            actual = method(data, source="OPEN")
            self.assertAlmostEqual(actual.iloc[-1], 5.5)
            pd.testing.assert_series_equal(actual, method(data, 20, source="open"))

    def test_empty_or_insufficient(self):
        for name in NAMES:
            method = getattr(self.engine, name.lower())
            self.assertTrue(method(self.df.iloc[:0], 5).empty)
            self.assertTrue(method(self.df, 10**20).isna().all())

    def test_invalid_inputs(self):
        for name in NAMES:
            method = getattr(self.engine, name.lower())
            for period in (0, -1, True, 1.5, "3", None):
                with self.assertRaises(ValidationError):
                    method(self.df, period)
            with self.assertRaises(ValidationError):
                method(self.df, 3, source="high")

    def test_client_offline(self):
        with TemporaryDirectory() as root, patch("breezex.api.fetch", side_effect=AssertionError("Network")):
            client = BreezeX(api_key="a", api_secret="b", session_token="c", auto_refresh=False,
                             instrument_dir=root)
            for name in NAMES:
                pd.testing.assert_series_equal(getattr(client, name.lower())(self.df, 3),
                                               self.engine.calculate_indicator(self.df, name, period=3))
