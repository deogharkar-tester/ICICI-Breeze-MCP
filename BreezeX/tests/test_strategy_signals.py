from unittest import TestCase

import pandas as pd

from breezex import BreezeX, IndicatorEngine, ValidationError


class StrategySignalTests(TestCase):
    def setUp(self):
        self.ta = IndicatorEngine()
        self.data = pd.DataFrame({
            "Close": [10, 12, 11, 9, 11, 13],
            "Line": [11, 11, 11, 10, 10, 13],
            "Strong": pd.array([True, False, True, False, True, None], dtype="boolean"),
        }, index=pd.date_range("2026-01-05 09:15", periods=6, freq="min"))

    def test_nested_rules_and_sides(self):
        buy = [("close", ">", "line"), {"or": ["strong", ("close", ">=", 12)]}]
        sell = {"AND": [{"left": "close", "op": "<", "right": "line"}, ("strong", "==", False)]}
        self.assertEqual(self.ta.get_buy_signal(self.data, buy).tolist(),
                         [False, True, False, False, True, False])
        self.assertEqual(self.ta.get_sell_signal(self.data, sell).tolist(),
                         [False, False, False, True, False, False])
        self.assertEqual(self.ta.generate_signal(self.data, buy, sell).tolist(),
                         ["HOLD", "BUY", "HOLD", "SELL", "BUY", "HOLD"])
        self.assertIs(BreezeX.generate_signal, IndicatorEngine.generate_signal)

    def test_conflicts_and_unknown(self):
        signals = self.ta.generate_signal(self.data, "Strong", ("close", "<=", 10))
        self.assertEqual(signals.tolist(), ["CONFLICT", "HOLD", "BUY", "SELL", "BUY", pd.NA])
        self.assertEqual(self.ta.generate_signal(self.data, sell_conditions="Strong").iloc[0], "SELL")
        self.assertTrue(pd.isna(self.ta.generate_signal(self.data, ("close", ">", 0), "Strong").iloc[-1]))

    def test_missing_logic(self):
        data = self.data.assign(a=[None, None, 1, 2, 3, 4])
        rules = [("a", "!=", 2), "strong"]
        self.assertEqual(self.ta.check_conditions(data, rules).tolist(),
                         [pd.NA, False, True, False, True, pd.NA])
        self.assertEqual(self.ta.check_conditions(data, rules, logic="or").tolist(),
                         [True, pd.NA, True, False, True, True])
        self.assertTrue(pd.isna(self.ta.check_conditions(data, ("close", "!=", "a")).iloc[0]))

    def test_crossing_closed_rows(self):
        data = self.data.assign(is_closed=[True, False, True, True, True, False])
        buy = ("close", "CROSSOVER", "line")
        sell = ("close", "crossunder", 10)
        self.assertEqual(self.ta.generate_signal(data, buy, sell, completed_only=True).tolist(),
                         [pd.NA, pd.NA, "HOLD", "SELL", "BUY", pd.NA])
        pd.testing.assert_series_equal(self.ta.check_conditions(data, buy),
                                       self.ta.crossover(data, "close", "line"), check_names=False)

    def test_indicators_and_prefix(self):
        data = self.ta.calculate_indicators(self.data, {"sma": [2, 3]})
        original = data.copy()
        rules = [("SMA_2", ">", "SMA_3"), ("close", ">", 0)]
        full = self.ta.generate_signal(data, rules)
        self.assertEqual(full.tolist(), [pd.NA, pd.NA, "BUY", "HOLD", "HOLD", "BUY"])
        for n in range(len(data)):
            pd.testing.assert_series_equal(self.ta.generate_signal(data.iloc[:n], rules), full.iloc[:n])
        pd.testing.assert_frame_equal(data, original)

    def test_invalid_rules(self):
        cyclic = []
        cyclic.append(cyclic)
        for rule in [cyclic, [], {}, "close", "missing", ("close",), ("close", "=", 3),
                     ("close", ">", True), ("close", ">", float("nan")), ("close", ">", "unknown"),
                     {"OR": []}, {"XOR": ["strong"]}, {"AND": "strong"},
                     {"OR": [("close", ">", 0), "bad"]}, "__import__('os')"]:
            with self.subTest(rule=rule), self.assertRaises(ValidationError):
                self.ta.check_conditions(self.data, rule)
        with self.assertRaises(ValidationError):
            self.ta.generate_signal(self.data)
        with self.assertRaises(ValidationError):
            self.ta.check_conditions(self.data, "Strong", logic="xor")
