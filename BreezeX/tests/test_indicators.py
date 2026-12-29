from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from breezex import BreezeX, IndicatorEngine, ValidationError


class IndicatorTests(TestCase):
    def setUp(self):
        self.engine = IndicatorEngine()
        self.df = pd.DataFrame({"High": [12, 15, 17, 20], "Low": [8, 9, 11, 14],
                                "Close": [10, 12, 15, 18]}, index=pd.Index([1, 3, 5, 7], name="bar"))

    def calc(self, key, **params):
        return self.engine.calculate_indicator(self.df, key, **params)

    def test_builtins(self):
        self.assertEqual(self.calc(" hl2 ").tolist(), [10, 12, 14, 17])
        self.assertEqual(self.calc("HLC3").tolist(), [10, 12, 43/3, 52/3])
        self.assertEqual(self.calc("change", period=2).dropna().tolist(), [5, 6])
        self.assertTrue(self.calc("change", period=10).isna().all())

    def test_batch_and_index(self):
        before = self.df.copy()
        result = self.engine.calculate_indicators(self.df, {"change": [1, 3], "hl2": True})
        self.assertEqual(result.columns.tolist()[-3:], ["CHANGE_1", "CHANGE_3", "HL2"])
        self.assertTrue(result.index.identical(self.df.index))
        pd.testing.assert_frame_equal(self.df, before)
        self.assertEqual(result.CHANGE_3.dropna().tolist(), [8])

    def test_live_and_history(self):
        self.df["is_closed"] = [True, True, True, False]
        self.df["volume"] = pd.array([None, 1, 2, 3], dtype="Int64")
        self.assertEqual(self.calc("change", completed_only=True).dropna().tolist(), [2, 3])
        self.df["is_complete"] = [True, False, True, False]
        result = self.calc("change", completed_only=True)
        self.assertEqual(result.dropna().tolist(), [5])
        self.assertEqual(result.index.tolist(), [1, 3, 5, 7])
        self.assertEqual(self.calc("change").dropna().tolist(), [2, 3, 3])

    def test_no_future_dependency(self):
        for key in ("CHANGE", "HLC3", "HL2"):
            pd.testing.assert_series_equal(self.calc(key).iloc[:3],
                self.engine.calculate_indicator(self.df.iloc[:3], key))

    def test_missing_and_empty(self):
        self.df["Close"] = ["10", None, "15", "18"]
        self.assertEqual(self.calc("CHANGE").dropna().tolist(), [3])
        self.df = pd.DataFrame(columns=["close", "is_closed"])
        self.assertTrue(self.calc("change", completed_only=True).empty)

    def test_bad_candle_order(self):
        for stamps in ([1, 3, 2, 4], [1, 1, 2, 3], [1, 2, 3, None]):
            self.df["timestamp"] = stamps
            with self.assertRaises(ValidationError):
                self.calc("HL2")
        self.df = self.df.drop(columns="timestamp")
        self.df.index = pd.date_range("2026-01-01", periods=4)[::-1]
        with self.assertRaises(ValidationError):
            self.calc("HL2")

    def test_invalid_inputs(self):
        for data in (None, pd.DataFrame({"open": [1]}), pd.DataFrame({"close": [True]}),
                     pd.DataFrame({"close": [float("inf")]}), pd.DataFrame({"close": ["bad"]}),
                     self.df.assign(close=1), pd.concat([self.df, self.df])):
            with self.assertRaises(ValidationError):
                self.engine.calculate_indicator(data, "change")
        for params in ({"period": 0}, {"period": -1}, {"period": True}, {"period": 2.1},
                       {"wrong": 3}, {"completed_only": True}, {"completed_only": 1}):
            with self.assertRaises(ValidationError):
                self.calc("change", **params)
        with self.assertRaises(ValidationError):
            self.calc("unknown")

    def test_custom_isolation_and_mutation(self):
        def custom(data, scale):
            data["close"] *= scale
            return data.close
        self.engine.register_indicator("Scaled", custom)
        self.assertEqual(self.calc("scaled", scale=2).tolist(), [20, 24, 30, 36])
        self.assertEqual(self.df.Close.iloc[0], 10)
        self.assertNotIn("SCALED", IndicatorEngine().get_supported_indicators())
        with self.assertRaises(ValidationError):
            self.engine.register_indicator("scaled", custom)
        with self.assertRaises(ValidationError):
            self.calc("scaled")

    def test_multiple_outputs(self):
        self.engine.register_indicator("bands", lambda f: pd.DataFrame(
            {"above": f.close > 11, "offset": f.close - 11}), required_columns=["Close"])
        result = self.engine.calculate_indicators(self.df, {"bands": {}})
        self.assertEqual(result.ABOVE.tolist(), [False, True, True, True])
        self.assertEqual(result.OFFSET.tolist(), [-1, 1, 4, 7])

    def test_invalid_custom_results(self):
        for i, callback in enumerate((lambda f: 5, lambda f: f.close.iloc[::-1],
                                      lambda f: pd.DataFrame({"a": f.close, "A": f.close}),
                                      lambda f: f.close * float("inf"))):
            name = f"custom_{i}"
            self.engine.register_indicator(name, callback)
            with self.assertRaises(ValidationError):
                self.calc(name)

    def test_collisions(self):
        self.df["hl2"] = 1
        for config in ({}, {"hl2": True}, {"change": [1, 1]}, {"change": []}):
            with self.assertRaises(ValidationError):
                self.engine.calculate_indicators(self.df, config)

    def test_client_without_broker_calls(self):
        with TemporaryDirectory() as root, patch("breezex.api.fetch", side_effect=AssertionError("Network")):
            client = BreezeX(api_key="a", api_secret="b", session_token="c", auto_refresh=False,
                             instrument_dir=root)
            self.assertIn("CHANGE", client.get_supported_indicators())
            pd.testing.assert_series_equal(client.calculate_indicator(self.df, "change"), self.calc("CHANGE"))
