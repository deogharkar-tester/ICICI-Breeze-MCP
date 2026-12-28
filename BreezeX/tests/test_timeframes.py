from datetime import datetime
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from breezex import BreezeX, InvalidResponseError, ValidationError, api
from breezex.trading_calendar import IST


class CandleAccuracy(TestCase):
    def setUp(self):
        self.client = BreezeX(api_key="a", api_secret="b", session_token="c",
                              auto_refresh=False, instrument_dir=self.enterContext(TemporaryDirectory()))
        self.fetch = self.enterContext(patch.object(api, "history"))
        self.now = self.enterContext(patch("breezex.trading_calendar._now"))
        self.now.return_value = datetime(2026, 12, 30, 10, tzinfo=IST)

    def bars(self, times, tf=15, day="2026-12-24", expiry=None, **opts):
        self.fetch.return_value = {"data": [
            dict(datetime=f"{day} {clock}", open=i+1, high=i+4, low=i, close=i+2,
                 volume=i+1, open_interest=i+10) for i, clock in enumerate(times)]}
        return self.client.get_long_term_historical_data(
            "NIFTY", "NFO" if expiry else "INDEX", tf, day, day,
            expiry=expiry, include_quality=True, **opts)

    def test_ohlcv_and_last_oi(self):
        row = self.bars(["09:15", "09:20", "09:25"]).iloc[0]
        self.assertEqual([row.open, row.high, row.low, row.close, row.volume, row.open_interest],
                         [1, 6, 0, 4, 6, 12])
        self.assertTrue(row.is_complete)
        self.assertEqual(row.expected_count, 3)
        self.assertFalse(row.is_short)

    def test_in_progress_and_boundary(self):
        times = ["09:15", "09:20", "09:25"]
        self.now.return_value = datetime(2026, 12, 24, 9, 29, tzinfo=IST)
        self.assertFalse(self.bars(times).is_closed.item())
        self.assertTrue(self.bars(times, completed_only=True).empty)
        self.now.return_value = datetime(2026, 12, 24, 9, 30, tzinfo=IST)
        self.assertTrue(self.bars(times, completed_only=True).is_complete.item())

    def test_gap(self):
        times = ["09:15", "09:25"]
        row = self.bars(times).iloc[0]
        self.assertTrue(row.is_closed)
        self.assertFalse(row.is_complete)
        self.assertEqual(row.source_count, 2)
        self.assertTrue(self.bars(times, completed_only=True).empty)

    def test_short_expiry_and_extended(self):
        times = ["15:15", "15:20", "15:25", "15:30", "15:35", "15:40"]
        for day, count in [("2026-12-24", 6), ("2026-12-29", 3)]:
            row = self.bars(times, 60, day, "2026-12-29", completed_only=True).iloc[0]
            self.assertEqual(row.expected_count, count)
            self.assertTrue(row.is_short)
            self.assertEqual(row.candle_end.minute, 15 + count * 5)
            self.assertEqual(self.fetch.call_args.kwargs["interval"], "5minute")

    def test_daily(self):
        self.now.return_value = datetime(2026, 12, 24, 15, 29, tzinfo=IST)
        self.assertTrue(self.bars(["00:00"], "DAY", completed_only=True).empty)
        self.now.return_value = datetime(2026, 12, 24, 15, 30, tzinfo=IST)
        self.assertTrue(self.bars(["00:00"], "DAY", strict=True).is_complete.item())

    def test_special_session(self):
        row = self.bars(["14:20", "14:25"], 10, "2026-11-08").iloc[0]
        self.assertEqual(row.timestamp, pd.Timestamp("2026-11-08 14:20"))
        self.assertTrue(row.is_complete)

    def test_bad_fields(self):
        with self.assertRaises(ValidationError):
            self.bars([], completed_only=1)
        with self.assertRaises(InvalidResponseError):
            self.bars(["09:16"], strict=True)

    def test_multiple_sessions(self):
        self.fetch.return_value = {"data": [
            dict(datetime=stamp, open=1, high=2, low=1, close=2, volume=3)
            for stamp in ("2026-12-23 15:25", "2026-12-24 09:15")]}
        frame = self.client.get_long_term_historical_data(
            "NIFTY", "INDEX", 60, "2026-12-23", "2026-12-24", include_quality=True)
        self.assertEqual(frame.timestamp.dt.strftime("%H:%M").tolist(), ["15:15", "09:15"])
        self.assertEqual(frame.volume.tolist(), [3, 3])
        self.assertEqual(frame.expected_count.tolist(), [3, 12])

    def test_invalid_ohlcv(self):
        for fields in (dict(high=1), dict(volume=-1)):
            bar = dict(datetime="2026-12-24 09:15", open=1, high=2, low=1, close=2, volume=3)
            bar.update(fields)
            self.fetch.return_value = {"data": [bar]}
            with self.assertRaises(InvalidResponseError):
                self.client.get_long_term_historical_data(
                    "NIFTY", "INDEX", 5, "2026-12-24", "2026-12-24", strict=True)
