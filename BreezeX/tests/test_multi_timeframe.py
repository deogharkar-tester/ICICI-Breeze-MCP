from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from breezex import IndicatorEngine, ValidationError


def candles(n=30, start="2026-01-05 09:15", freq="min"):
    x = pd.Series(range(100, 100+n))
    return pd.DataFrame(dict(timestamp=pd.date_range(start, periods=n, freq=freq),
                             open=x, high=x+2, low=x-1, close=x+1, volume=x, open_interest=x))


class MultiTimeframeTests(TestCase):
    def setUp(self):
        self.ta = IndicatorEngine()
        self.clock = patch("breezex.trading_calendar._now", return_value=pd.Timestamp(
            "2026-01-07 16:00", tz="Asia/Kolkata"))
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def test_values_and_timezone(self):
        data = candles().set_index("timestamp").tz_localize("Asia/Kolkata").tz_convert("UTC")
        original = data.copy()
        frames = self.ta.get_multi_timeframe_data(data, [5, "15minute"])
        first = frames[5].iloc[0]
        self.assertEqual(first.timestamp, pd.Timestamp("2026-01-05 09:15"))
        self.assertEqual(first.candle_end, pd.Timestamp("2026-01-05 09:20"))
        self.assertEqual([first.open, first.high, first.low, first.close, first.volume,
                          first.open_interest], [100, 106, 99, 105, 510, 104])
        self.assertEqual(len(frames["15minute"]), 2)
        pd.testing.assert_frame_equal(data, original)

    def test_sessions_and_short_end(self):
        data = pd.concat([candles(75, freq="5min"), candles(3, "2026-01-06 09:15", "5min")],
                         ignore_index=True)
        frames = self.ta.get_multi_timeframe_data(data, [60, "DAY"], source_timeframe=5)
        self.assertEqual(len(frames[60]), 7)
        last = frames[60].iloc[-1]
        self.assertTrue(last.is_short)
        self.assertEqual(last.expected_count, 3)
        self.assertEqual(last.candle_end, pd.Timestamp("2026-01-05 15:30"))
        self.assertEqual(frames["DAY"].source_count.tolist(), [75])

    def test_partial_and_missing(self):
        data = candles(20).drop(index=2)
        data["is_partial"] = data.index == 7
        data["is_closed"] = data.index != 12
        data["is_complete"] = True
        data["volume"] = data.volume.astype("Int64")
        data.loc[16, "volume"] = None
        all_bars = self.ta.resample_candles(data, 5, completed_only=False)
        self.assertEqual(all_bars.is_complete.tolist(), [False, False, False, True])
        self.assertEqual(all_bars.source_count.tolist(), [4, 5, 5, 5])
        complete = self.ta.resample_candles(data, 5)
        self.assertEqual(len(complete), 1)
        self.assertTrue(pd.isna(complete.volume.iloc[0]))
        data.loc[17, "is_complete"] = False
        self.assertTrue(self.ta.resample_candles(data, 5).empty)

    def test_running_and_no_lookahead(self):
        data = candles(15)
        with patch("breezex.trading_calendar._now", return_value=pd.Timestamp(
                "2026-01-05 09:29:59", tz="Asia/Kolkata")):
            before = self.ta.calculate_mtf_indicators(data, [5], {"sma": [2]})[5]
        after = self.ta.calculate_mtf_indicators(data, [5], {"sma": [2]})[5]
        self.assertEqual(len(before), 2)
        pd.testing.assert_frame_equal(before, after.iloc[:2])
        self.assertEqual(after.SMA_2.iloc[2], 112.5)

    def test_trend_and_empty(self):
        for data, expected in [(candles(), "BULLISH"), (candles().assign(close=110, open=110,
                high=111, low=109), "NEUTRAL"), (candles().iloc[:0], "INSUFFICIENT_DATA")]:
            trend = self.ta.get_mtf_trend(data, [5, 15], fast_period=2, slow_period=3)
            self.assertEqual(trend.trend.tolist(), [expected, "INSUFFICIENT_DATA"])
        data = candles()
        data[["open", "high", "low", "close"]] = data[["open", "high", "low", "close"]].iloc[::-1].to_numpy()
        self.assertEqual(self.ta.get_mtf_trend(data, [1]).trend.iloc[0], "BEARISH")

    def test_source_end(self):
        data = candles(3, freq="5min")
        data["candle_end"] = data.timestamp + pd.Timedelta(minutes=5)
        with self.assertRaises(ValidationError):
            self.ta.resample_candles(data, 15)
        self.assertEqual(len(self.ta.resample_candles(data, 15, source_timeframe=5)), 1)

    def test_validation(self):
        for targets in ([], [0], [5, "5minute"], [7], [1], "DAY"):
            with self.assertRaises(ValidationError):
                self.ta.get_multi_timeframe_data(candles(), targets, source_timeframe=5)
        for data in (candles().drop(columns="timestamp"), candles().assign(volume=-1),
                     candles().assign(is_closed="false"), candles(start="2026-01-05 09:14"),
                     candles().assign(high=0), candles().iloc[::-1]):
            with self.assertRaises(ValidationError):
                self.ta.resample_candles(data, 5)
        with self.assertRaises(ValidationError):
            self.ta.get_mtf_trend(candles(), [1], fast_period=5, slow_period=5)

    def test_special_session_and_index_expiry(self):
        with patch("breezex.trading_calendar._now", return_value=pd.Timestamp(
                "2026-12-30 16:00", tz="Asia/Kolkata")):
            special = candles(70, "2026-11-08 14:20")
            day = self.ta.resample_candles(special, "DAY")
            self.assertEqual(day.expected_count.tolist(), [70])
            data = candles(375, "2026-12-29 09:15")
            self.assertTrue(self.ta.resample_candles(data, "DAY", segment="NFO").empty)
            expiry = self.ta.resample_candles(data, "DAY", segment="NFO", index_expiry="2026-12-29")
            self.assertEqual(expiry.expected_count.tolist(), [375])
