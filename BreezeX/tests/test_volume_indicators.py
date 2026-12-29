from unittest import TestCase

import pandas as pd

from breezex import IndicatorEngine, ValidationError

NAMES = ("VWAP", "OBV", "MFI", "VOLUME_SMA")


class VolumeTests(TestCase):
    def setUp(self):
        self.e = IndicatorEngine()
        x = pd.Series([10, 12, 11, 11, 14, 13] * 4)
        self.data = pd.DataFrame(dict(high=x+1, low=x-1, close=x, volume=[100, 200, 50, 20, 60, 30]*4))

    def test_typical_weighting(self):
        self.data.loc[0, "high"] = 14
        result = self.e.vwap(self.data)
        self.assertEqual(result.iloc[0], 11)
        self.assertAlmostEqual(result.iloc[1], 3500/300)
        self.assertAlmostEqual(result.iloc[2], 4050/350)

    def test_timezone_and_cumulative(self):
        data = self.data.iloc[:3].copy()
        data.index = pd.date_range("2026-12-28 18:29", periods=3, freq="min", tz="UTC")
        self.assertEqual(self.e.vwap(data).iloc[1], 12)
        self.assertAlmostEqual(self.e.vwap(data, reset_daily=False).iloc[1], 3400/300)
        data["timestamp"] = data.index.tz_convert("Asia/Kolkata").tz_localize(None)
        self.assertAlmostEqual(self.e.vwap(data).iloc[2], 2950/250)

    def test_missing_zero_and_restart(self):
        self.data["volume"] = pd.array([0, 20, None, 40, 0, 10]*4, dtype="Int64")
        vwap = self.e.vwap(self.data)
        self.assertTrue(pd.isna(vwap.iloc[0]))
        self.assertTrue(pd.isna(vwap.iloc[2]))
        self.assertAlmostEqual(vwap.iloc[4], 680/60)
        self.assertEqual(self.e.obv(self.data).iloc[:6].dropna().tolist(), [0, 20, 40, 40, 30])
        self.assertTrue(self.e.volume_sma(self.data, 2).iloc[2:4].isna().all())
        self.assertTrue(self.e.mfi(self.data, 2).iloc[2:4].isna().all())

    def test_signed_volume(self):
        self.assertEqual(self.e.obv(self.data).iloc[:6].tolist(), [100, 300, 250, 250, 310, 280])
        self.data.loc[2, "close"] = None
        self.assertEqual(self.e.obv(self.data).iloc[3], 20)

    def test_directional_money_flow(self):
        out = self.e.mfi(self.data, 2)
        self.assertAlmostEqual(out.iloc[2], 100 * 2400 / 2950)
        self.assertEqual(out.iloc[3:5].tolist(), [0, 100])
        self.assertEqual(self.e.mfi(self.data.assign(volume=0), 2).dropna().unique().tolist(), [50])
        self.assertEqual(self.e.mfi(self.data).first_valid_index(), 14)
        self.assertEqual(self.e.volume_sma(self.data).first_valid_index(), 19)

    def test_closed_batch_and_no_lookahead(self):
        self.data["is_closed"] = [True]*23+[False]
        original = self.data.copy()
        result = self.e.calculate_indicators(self.data, dict.fromkeys(NAMES, True), completed_only=True)
        for name in NAMES:
            method = getattr(self.e, name.lower())
            self.assertTrue(pd.isna(result[name].iloc[-1]))
            pd.testing.assert_series_equal(result[name].iloc[:-1], method(self.data.iloc[:-1]))
            pd.testing.assert_series_equal(method(self.data).iloc[:21], method(self.data.iloc[:21]))
        pd.testing.assert_frame_equal(self.data, original)

    def test_minimal_frames_and_empty(self):
        self.assertEqual(self.e.volume_sma(self.data[["volume"]], 2).iloc[1], 150)
        self.assertEqual(self.e.obv(self.data[["volume","close"]]).iloc[1], 300)
        for name in NAMES:
            self.assertTrue(self.e.calculate_indicator(self.data.iloc[:0], name).empty)

    def test_invalid_inputs(self):
        for name in NAMES:
            for bad in (self.data.assign(volume=-1), self.data.drop(columns="volume")):
                with self.assertRaises(ValidationError):
                    self.e.calculate_indicator(bad, name)
        with self.assertRaises(ValidationError):
            self.e.vwap(self.data, reset_daily=1)
        with self.assertRaises(ValidationError):
            self.e.mfi(self.data, 0)
        with self.assertRaises(ValidationError):
            self.e.volume_sma(self.data, True)
        with self.assertRaises(ValidationError):
            self.e.vwap(self.data.assign(low=100))
