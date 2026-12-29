from fractions import Fraction
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from breezex import BreezeX, IndicatorEngine, ValidationError

NAMES = ("RSI", "MACD", "STOCHASTIC", "CCI", "ROC")


def ema(values, period):
    # Expand the geometric weights directly for an independent exact reference.
    decay = Fraction(period - 1, period + 1)
    seed = sum(values[:period]) / period
    return [seed * decay ** i + (1 - decay) * sum(
        value * decay ** j for j, value in enumerate(reversed(values[period:period+i])))
        for i in range(len(values) - period + 1)]


class MomentumTests(TestCase):
    def setUp(self):
        self.e = IndicatorEngine()
        x = pd.Series([10, 12, 11, 14, 13, 15, 11, 13, 18, 19, 14, 16] * 4,
                      index=pd.date_range("2026-01-01", periods=48, tz="Asia/Kolkata"))
        self.df = pd.DataFrame({"High": x + 2, "Low": x - 1, "Close": x})

    def test_wilder(self):
        out = self.e.rsi(self.df, 3)
        self.assertAlmostEqual(out.iloc[3], 100 * 5 / 6)
        self.assertAlmostEqual(out.iloc[4], 100 * 2 / 3)
        for direction, expected in [(1, 100), (-1, 0)]:
            prices = pd.DataFrame({"close": [50 + direction * i for i in range(20)]})
            self.assertEqual(self.e.rsi(prices).iloc[-1], expected)

    def test_macd_exact_reference(self):
        x = list(map(Fraction, self.df.Close.iloc[:12]))
        line = [a - b for a, b in zip(ema(x, 3)[2:], ema(x, 5), strict=True)]
        signal = ema(line, 3)
        out = self.e.macd(self.df.iloc[:12], 3, 5, 3)
        for column, values in (("MACD", line), ("MACD_SIGNAL", signal),
                               ("MACD_HIST", [a-b for a, b in zip(line[2:], signal, strict=True)])):
            for actual, expected in zip(out[column].dropna(), values, strict=True):
                self.assertAlmostEqual(actual, float(expected), places=11)

    def test_stochastic_smoothing(self):
        out = self.e.stochastic(self.df, 3, 2, 2)
        raw = []
        for i in range(2, len(self.df)):
            window = self.df.iloc[i-2:i+1]
            low, high = min(window.Low), max(window.High)
            raw.append(100 * (window.Close.iloc[-1] - low) / (high - low))
        k = [(a+b)/2 for a, b in zip(raw, raw[1:])]
        d = [(a+b)/2 for a, b in zip(k, k[1:])]
        for col, expected in (("STOCH_K", k), ("STOCH_D", d)):
            for a, b in zip(out[col].dropna(), expected, strict=True):
                self.assertAlmostEqual(a, b)

    def test_cci_typical_price(self):
        self.df.loc[self.df.index[2], "High"] += 3
        result = self.e.cci(self.df, 4)
        for i in range(3, len(self.df)):
            w = [Fraction(sum(row), 3) for row in self.df.iloc[i-3:i+1].itertuples(index=False, name=None)]
            mean = sum(w) / 4
            mad = sum(abs(item - mean) for item in w) / 4
            self.assertAlmostEqual(result.iloc[i], float((w[-1] - mean) / (Fraction(15, 1000) * mad)))

    def test_roc_and_source(self):
        data = pd.DataFrame({"open": [0, 10, 15, 12]})
        result = self.e.roc(data, 1, source="OPEN")
        self.assertTrue(result.iloc[:2].isna().all())
        self.assertEqual(result.iloc[2:].tolist(), [50, -20])
        self.assertTrue(self.e.macd(data, 1, 2, 1, source="open").MACD.notna().any())

    def test_flat_conventions_and_warmup(self):
        flat = self.df * 0 + 100
        result = self.e.calculate_indicators(flat, dict.fromkeys(NAMES, True))
        for key, first, value in (("RSI", 15, 50), ("MACD", 26, 0), ("MACD_SIGNAL", 34, 0),
                                   ("MACD_HIST", 34, 0), ("STOCH_K", 16, 50), ("STOCH_D", 18, 50),
                                   ("CCI", 20, 0), ("ROC", 11, 0)):
            self.assertEqual(result[key].first_valid_index(), self.df.index[first-1])
            self.assertTrue((result[key].dropna() == value).all())

    def test_gaps_and_no_future_leakage(self):
        data = pd.concat([self.df, self.df], ignore_index=True)
        data.loc[47] = float("nan")
        for key in NAMES:
            method = getattr(self.e, key.lower())
            full = method(data)
            compare = pd.testing.assert_frame_equal if isinstance(full, pd.DataFrame) else pd.testing.assert_series_equal
            compare(full.iloc[:40], method(data.iloc[:40]))
            if key != "ROC":
                compare(full.iloc[48:], method(data.iloc[48:]))
            else:
                self.assertTrue(pd.isna(full.iloc[57]))

    def test_completed_batch_and_client(self):
        data = self.df.copy()
        data["is_closed"] = [True]*47 + [False]
        original = data.copy()
        with TemporaryDirectory() as root, patch("breezex.api.fetch", side_effect=AssertionError("Network")):
            client = BreezeX(api_key="a", api_secret="b", session_token="c", auto_refresh=False,
                             instrument_dir=root)
            result = client.calculate_indicators(data, dict.fromkeys(NAMES, True), completed_only=True)
            for name in NAMES:
                direct = getattr(client, name.lower())(data, completed_only=True)
                if isinstance(direct, pd.Series):
                    direct = direct.to_frame()
                pd.testing.assert_frame_equal(result[direct.columns], direct)
                self.assertTrue(direct.iloc[-1].isna().all())
        pd.testing.assert_frame_equal(data, original)

    def test_invalid_and_empty(self):
        for name in NAMES:
            self.assertTrue(self.e.calculate_indicator(self.df.iloc[:0], name).empty)
        for name, kwargs in (("MACD", {"fast_period": 26}), ("MACD", {"signal_period": False}),
                             ("STOCHASTIC", {"smooth_d": 0}), ("STOCHASTIC", {"smooth_k": 1.5}),
                             ("CCI", {"period": -1}), ("ROC", {"source": "missing"}),
                             ("RSI", {"period": 0})):
            with self.assertRaises(ValidationError):
                self.e.calculate_indicator(self.df, name, **kwargs)
        with self.assertRaises(ValidationError):
            self.e.stochastic(self.df[["Close"]])
