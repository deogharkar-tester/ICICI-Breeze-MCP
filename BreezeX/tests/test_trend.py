from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from breezex import BreezeX, IndicatorEngine, ValidationError

NAMES = ("SUPERTREND", "ADX", "PARABOLIC_SAR", "AROON")


class TrendTests(TestCase):
    def setUp(self):
        self.engine = IndicatorEngine()
        x = pd.Series([10, 11, 12, 13, 14, 10, 9, 8, 12, 14] * 4,
                      index=pd.date_range("2026-01-01", periods=40, tz="Asia/Kolkata"))
        self.df = pd.DataFrame({"High": x + 1, "Low": x - 1, "Close": x})

    def test_supertrend_gaps_and_reversals(self):
        trend = self.engine.supertrend(self.df, 2, 1)
        self.assertEqual(trend.SUPERTREND_DIRECTION.iloc[1:10].tolist(), [-1,-1,-1,1,-1,-1,-1,1,1])
        self.assertEqual(trend.SUPERTREND.iloc[1:7].tolist(), [13, 13, 13, 12, 13.5, 11.75])
        expected = trend.SUPERTREND_LOWER.where(trend.SUPERTREND_DIRECTION == 1, trend.SUPERTREND_UPPER)
        pd.testing.assert_series_equal(expected, trend.SUPERTREND, check_names=False)

    def test_adx_wilder_gap_and_tie(self):
        result = self.engine.adx(self.df, 2)
        self.assertAlmostEqual(result.PLUS_DI.iloc[2], 50)
        self.assertAlmostEqual(result.MINUS_DI.iloc[2], 0)
        # At the down gap TR=5 and -DM=4. Smoothed TR=3.5, +DM=0.5, -DM=2.
        self.assertAlmostEqual(result.PLUS_DI.iloc[5], 100 / 7)
        self.assertAlmostEqual(result.MINUS_DI.iloc[5], 400 / 7)
        self.assertAlmostEqual(result.ADX.iloc[5], (100 + 60) / 2)
        outside = pd.DataFrame(dict(high=[10,11,12], low=[8,7,6], close=[9,9,9]))
        self.assertEqual(self.engine.adx(outside, 1).iloc[-1].tolist(), [0, 0, 0])

    def test_sar_clamp_acceleration_and_reversal(self):
        sar = self.engine.parabolic_sar(self.df, step=0.1, max_step=0.2)
        self.assertTrue(pd.isna(sar.iloc[0]))
        self.assertEqual(sar.iloc[1:4].tolist(), [9, 9, 9.8])
        self.assertAlmostEqual(sar.iloc[4], 10.64)
        self.assertEqual(sar.iloc[5], 15)
        self.assertEqual(sar.iloc[6], 15)
        self.assertAlmostEqual(sar.iloc[7], 13.6)

    def test_aroon_latest_tie(self):
        data = pd.DataFrame(dict(high=[10, 12, 12, 11, 9], low=[6, 7, 6, 8, 5]))
        result = self.engine.aroon(data, 3)
        self.assertAlmostEqual(result.AROON_UP.iloc[3], 200/3)
        self.assertAlmostEqual(result.AROON_DOWN.iloc[3], 200/3)
        self.assertAlmostEqual(result.AROON_OSC.iloc[4], -200/3)

    def test_flat_and_warmup(self):
        data = self.df * 0 + 10
        out = self.engine.calculate_indicators(data, dict.fromkeys(NAMES, True))
        for key, bar, value in (("SUPERTREND",10,10), ("SUPERTREND_DIRECTION",10,-1),
                                ("PLUS_DI",15,0), ("MINUS_DI",15,0), ("ADX",28,0),
                                ("PARABOLIC_SAR",2,10), ("AROON_UP",15,100),
                                ("AROON_DOWN",15,100), ("AROON_OSC",15,0)):
            self.assertEqual(out[key].first_valid_index(), data.index[bar-1])
            self.assertTrue((out[key].dropna() == value).all())

    def test_missing_bar_resets_and_no_future_data(self):
        data = pd.concat([self.df, self.df], ignore_index=True)
        data.loc[39, "High"] = None
        for name in NAMES:
            method = getattr(self.engine, name.lower())
            full = method(data)
            compare = pd.testing.assert_series_equal if name == "PARABOLIC_SAR" else pd.testing.assert_frame_equal
            compare(full.iloc[40:], method(data.iloc[40:]))
            compare(full.iloc[:32], method(data.iloc[:32]))

    def test_batch_completed_and_client(self):
        data = self.df.copy()
        data["is_closed"] = [True] * 39 + [False]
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

    def test_empty_and_invalid(self):
        for name in NAMES:
            self.assertTrue(self.engine.calculate_indicator(self.df.iloc[:0], name).empty)
            with self.assertRaises(ValidationError):
                self.engine.calculate_indicator(self.df.assign(Low=100), name)
        for name, params in (("ADX", {"period": 0}), ("AROON", {"period": False}),
                             ("SUPERTREND", {"multiplier": float("inf")}), ("SUPERTREND", {"multiplier": -1}),
                             ("PARABOLIC_SAR", {"step": 0.3}), ("PARABOLIC_SAR", {"max_step": 2})):
            with self.assertRaises(ValidationError):
                self.engine.calculate_indicator(self.df, name, **params)
