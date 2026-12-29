from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase

import pandas as pd

from breezex import IndicatorEngine, ValidationError


class IndicatorCacheTests(TestCase):
    def setUp(self):
        self.ta = IndicatorEngine()
        self.reference = IndicatorEngine()
        self.reference.configure_indicator_cache(max_entries=0)
        close = pd.Series([12., 11., 15., 13., 14., None, 16., 17., 20., 18., 22., 19.])
        self.data = pd.DataFrame(dict(close=close, high=close+2, low=close-1))
        self.data.index = pd.date_range("2026-01-01", periods=len(close))

    def test_all_incremental_paths(self):
        for name in ("EMA", "WMA", "CHANGE", "DONCHIAN_CHANNEL", "HIGHER_HIGH",
                     "HIGHER_LOW", "LOWER_HIGH", "LOWER_LOW", "HL2", "HLC3"):
            params = {} if name in ("HL2", "HLC3") else {"period": 3}
            for end in (1, 2, 4, 5, 7, 8, 9, 12):
                with self.subTest(name=name, end=end):
                    bars = self.data.iloc[:end]
                    actual = self.ta.calculate_indicator(bars, name, **params)
                    expected = self.reference.calculate_indicator(bars, name, **params)
                    compare = pd.testing.assert_series_equal if actual.ndim == 1 else pd.testing.assert_frame_equal
                    compare(actual, expected, check_exact=True)
        self.assertEqual(self.ta.get_indicator_cache_stats()["incremental"], 70)

    def test_edits_invalidate_and_returns_are_private(self):
        first = self.ta.ema(self.data, 2)
        first.iloc[-1] = -1
        second = self.ta.calculate_indicator(self.data.copy(), "ema", period=2)
        self.assertNotEqual(second.iloc[-1], -1)
        self.assertEqual(self.ta.get_indicator_cache_stats()["hits"], 1)
        self.data.iloc[-2, 0] = 500
        pd.testing.assert_series_equal(self.ta.ema(self.data, 2), self.reference.ema(self.data, 2))
        self.data.index = self.data.index.rename("bar")
        self.assertEqual(self.ta.ema(self.data, 2).index.name, "bar")
        self.assertEqual(self.ta.get_indicator_cache_stats()["misses"], 3)
        self.data.iloc[0, 0] = float("inf")
        with self.assertRaises(ValidationError):
            self.ta.ema(self.data, 2)

    def test_closed_filter_and_parameters(self):
        bars = self.data.assign(is_closed=True)
        bars.iloc[-1, -1] = False
        self.ta.ema(bars, 2, completed_only=True)
        bars.iloc[-1, 0] = 400
        self.assertTrue(pd.isna(self.ta.ema(bars, 2, completed_only=True).iloc[-1]))
        bars.iloc[-1, -1] = True
        self.assertEqual(self.ta.ema(bars, 2, completed_only=True).iloc[-1],
                         self.reference.ema(bars, 2).iloc[-1])
        self.ta.ema(bars, 2, source="high")
        self.ta.ema(bars, 3)
        stats = self.ta.get_indicator_cache_stats()
        self.assertEqual((stats["hits"], stats["incremental"], stats["entries"]), (1, 1, 3))

    def test_batch_and_custom(self):
        first = self.ta.calculate_indicators(self.data, {"donchian_channel": [2], "ema": [2]})
        first.iloc[-1, -1] = -1
        second = self.ta.calculate_indicators(self.data, {"donchian_channel": [2], "ema": [2]})
        self.assertNotEqual(second.iloc[-1, -1], -1)
        self.assertEqual(self.ta.get_indicator_cache_stats()["hits"], 2)
        calls = []
        def custom(frame):
            calls.append(1)
            return frame.close + len(calls)
        self.ta.register_indicator("dynamic", custom)
        for i in (1, 2):
            self.assertEqual(self.ta.calculate_indicator(self.data, "dynamic").iloc[-1], 19+i)

    def test_limits_and_reset(self):
        self.ta.configure_indicator_cache(max_entries=1)
        self.ta.sma(self.data, 2)
        self.ta.sma(self.data, 3)
        self.assertEqual(self.ta.get_indicator_cache_stats()["evictions"], 1)
        self.ta.clear_indicator_cache()
        self.assertEqual(self.ta.get_indicator_cache_stats()["entries"], 0)
        for limit in (0, 1):
            self.ta.configure_indicator_cache(max_bytes=limit)
            self.ta.sma(self.data, 2)
            self.assertEqual(self.ta.get_indicator_cache_stats()["bytes"], 0)
        for limit in (-1, False, 2.5):
            with self.assertRaises(ValidationError):
                self.ta.configure_indicator_cache(max_entries=limit)

    def test_concurrent_duplicates(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            values = list(pool.map(lambda _: self.ta.ema(self.data, 2), range(12)))
        for series in values:
            pd.testing.assert_series_equal(series, values[0])
        stats = self.ta.get_indicator_cache_stats()
        self.assertEqual((stats["misses"], stats["hits"]), (1, 11))

    def test_typed_keys_and_object_bypass(self):
        self.ta.crossover(self.data, "close", 1)
        with self.assertRaises(ValidationError):
            self.ta.crossover(self.data, "close", True)
        self.ta.ema(self.data.astype(object), 3)
        self.assertEqual(self.ta.get_indicator_cache_stats()["bypasses"], 1)

    def test_symbol_metadata_isolation(self):
        bars = self.data.copy()
        for name in ("ONE", "TWO", "ONE"):
            bars.attrs["trading_symbol"] = name
            self.ta.ema(bars, 2)
        stats = self.ta.get_indicator_cache_stats()
        self.assertEqual((stats["hits"], stats["entries"]), (1, 2))
