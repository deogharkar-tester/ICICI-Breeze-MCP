from statistics import mean, pstdev
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from breezex import BreezeX, IndicatorEngine, ValidationError

NAMES = ("ATR", "BOLLINGER_BANDS", "KELTNER_CHANNEL")


class VolatilityTests(TestCase):
    def setUp(self):
        self.e = IndicatorEngine()
        close = pd.Series([10, 15, 12, 13, 17, 9, 10, 14] * 4,
                          index=pd.date_range("2026-01-01", periods=32, tz="Asia/Kolkata"))
        self.df = pd.DataFrame({"High": close + 1, "Low": close - 1, "Close": close})

    def test_true_range_gap_and_wilder(self):
        self.assertEqual(self.e.atr(self.df, 1).iloc[:6].tolist(), [2, 6, 4, 2, 5, 9])
        result = self.e.atr(self.df, 3)
        self.assertTrue(result.iloc[:2].isna().all())
        self.assertEqual(result.iloc[2], 4)
        self.assertAlmostEqual(result.iloc[3], 10/3)
        self.assertAlmostEqual(result.iloc[4], 35/9)

    def test_bollinger_reference(self):
        result = self.e.bollinger_bands(self.df, 5, 1.5, source="high")
        for i in range(4, len(result)):
            window = self.df.High.iloc[i-4:i+1].tolist()
            avg, width = mean(window), 1.5 * pstdev(window)
            self.assertAlmostEqual(result.BB_MIDDLE.iloc[i], avg)
            self.assertAlmostEqual(result.BB_UPPER.iloc[i], avg + width)
            self.assertAlmostEqual(result.BB_LOWER.iloc[i], avg - width)

    def test_keltner_independent_windows(self):
        out = self.e.keltner_channel(self.df, period=2, atr_period=3, multiplier=1.5, source="Low")
        self.assertAlmostEqual(out.KC_MIDDLE.iloc[1], 11.5)
        self.assertTrue(pd.isna(out.KC_UPPER.iloc[1]))
        middle = (11.5 + 2 * 11) / 3
        self.assertAlmostEqual(out.KC_MIDDLE.iloc[2], middle)
        self.assertAlmostEqual(out.KC_UPPER.iloc[2], middle + 6)
        self.assertAlmostEqual(out.KC_LOWER.iloc[2], middle - 6)

    def test_flat_and_warmup(self):
        data = self.df * 0 + 5
        out = self.e.calculate_indicators(data, dict.fromkeys(NAMES, True))
        self.assertEqual(out.ATR.first_valid_index(), data.index[13])
        self.assertTrue((out.ATR.dropna() == 0).all())
        for label in ("BB", "KC"):
            for side in ("UPPER", "MIDDLE", "LOWER"):
                values = out[f"{label}_{side}"]
                self.assertEqual(values.first_valid_index(), data.index[19])
                self.assertTrue((values.dropna() == 5).all())

    def test_reset_and_no_lookahead(self):
        data = pd.concat([self.df, self.df], ignore_index=True)
        data.loc[31, "Close"] = None
        for name in NAMES:
            method = getattr(self.e, name.lower())
            compare = pd.testing.assert_series_equal if name == "ATR" else pd.testing.assert_frame_equal
            result = method(data)
            compare(result.iloc[:27], method(data.iloc[:27]))
            compare(result.iloc[32:], method(data.iloc[32:]))

    def test_client_batch_and_completed(self):
        data = self.df.copy()
        data["is_closed"] = [True]*31 + [False]
        original = data.copy()
        with TemporaryDirectory() as root, patch("breezex.api.fetch", side_effect=AssertionError("Network")):
            t = BreezeX(api_key="a", api_secret="b", session_token="c", auto_refresh=False, instrument_dir=root)
            batch = t.calculate_indicators(data, dict.fromkeys(NAMES, True), completed_only=True)
            for name in NAMES:
                direct = getattr(t, name.lower())(data, completed_only=True)
                if isinstance(direct, pd.Series):
                    direct = direct.to_frame()
                pd.testing.assert_frame_equal(batch[direct.columns], direct)
                self.assertTrue(direct.iloc[-1].isna().all())
        pd.testing.assert_frame_equal(data, original)

    def test_empty_short_and_alternate_source(self):
        for name in NAMES:
            method = getattr(self.e, name.lower())
            self.assertTrue(method(self.df.iloc[:0]).empty)
            self.assertTrue(method(self.df, period=10**20).isna().to_numpy().all())
        source = self.df.assign(open=self.df.Low)
        source.loc[source.index[10], "open"] = None
        out = self.e.keltner_channel(source, 3, 2, source="open")
        self.assertTrue(out.iloc[10:13].isna().all().all())
        self.assertEqual(self.e.bollinger_bands(self.df[["Close"]], 1).BB_UPPER.tolist(), self.df.Close.tolist())

    def test_invalid(self):
        for name, params in (("ATR", {"period": True}), ("BOLLINGER_BANDS", {"std_dev": 0}),
                             ("BOLLINGER_BANDS", {"source": "unknown"}), ("KELTNER_CHANNEL", {"atr_period": -1}),
                             ("KELTNER_CHANNEL", {"multiplier": float("inf")})):
            with self.assertRaises(ValidationError):
                self.e.calculate_indicator(self.df, name, **params)
        with self.assertRaises(ValidationError):
            self.e.atr(self.df.assign(Low=100))
