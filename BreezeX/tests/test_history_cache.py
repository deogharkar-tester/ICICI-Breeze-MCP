from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from breezex import BreezeX, NetworkError, ValidationError, api
from breezex.trading_calendar import IST


def response(**args):
    freq = dict(zip(["1day", "5minute", "1minute"], ["1D", "5min", "1min"]))
    times = pd.date_range(args["start"], args["end"], freq=freq[args["interval"]])
    return {"data": [dict(datetime=t.strftime("%Y-%m-%d %H:%M:%S"), open=1,
                          high=3, low=1, close=2, volume=4) for t in times if args["interval"] == "1day" or "09:15" <= t.strftime("%H:%M") < "15:45"]}


class HistoryCacheTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.clock = self.enterContext(patch("breezex.trading_calendar._now"))
        self.clock.return_value = datetime(2026, 12, 27, tzinfo=IST)
        self.fetch = self.enterContext(patch.object(api, "history", side_effect=response))

    def load(self, start=22, end=22, tf=15, **opts):
        client = BreezeX(instrument_dir=self.root, auto_refresh=False, api_key="a",
                         api_secret="b", session_token="c")
        opts.setdefault("use_cache", True)
        return client.get_long_term_historical_data(
            "NIFTY", "NFO" if "expiry" in opts else "INDEX", tf,
            f"2026-12-{start}", f"2026-12-{end}", **opts)

    def test_persistence_and_incremental(self):
        first = self.load()
        pd.testing.assert_frame_equal(first, self.load())
        hourly = self.load(tf=60, completed_only=True, include_quality=True)
        self.assertEqual(len(hourly), 7)
        self.assertEqual(self.fetch.call_count, 1)
        self.load(end=24)
        self.assertEqual(self.fetch.call_args.kwargs["start"].day, 23)
        self.load(tf=1)
        self.load(tf="DAY")
        self.load(tf="DAY")
        self.assertEqual(self.fetch.call_count, 4)

    def test_refresh_and_bypass(self):
        self.load()
        self.load(use_cache=False)
        self.load(refresh_cache=True)
        self.load()
        self.assertEqual(self.fetch.call_count, 3)
        with self.assertRaises(ValidationError):
            self.load(use_cache="yes")

    def test_contract_identity(self):
        for expiry, side, strike in [("2026-12-29", "CE", 25000), ("2026-12-29", "PE", 25000),
                                     ("2026-12-29", "CE", 25100), ("2027-01-05", "CE", 25000),
                                     ("2026-12-29", None, None)]:
            for _ in range(2):
                self.load(expiry=expiry, side=side, strike=strike)
        self.assertEqual(self.fetch.call_count, 5)

    def test_corruption(self):
        first = self.load()
        next(self.root.rglob("*.json")).write_bytes(b"broken")
        again = self.load()
        self.assertEqual(again.attrs["history"]["cache"]["errors"], 1)
        pd.testing.assert_frame_equal(first, again)
        self.load()
        self.assertEqual(self.fetch.call_count, 2)

    def test_interrupted(self):
        def interrupted(**args):
            if args["start"].day == 23:
                raise NetworkError("offline")
            return response(**args)
        self.fetch.side_effect = interrupted
        with self.assertRaises(NetworkError):
            self.load(end=24, tf=1)
        self.fetch.side_effect = response
        frame = self.load(end=24, tf=1, strict=True)
        self.assertEqual(self.fetch.call_args.kwargs["start"].day, 23)
        self.assertEqual(len(frame), 1125)
        self.assertEqual(frame.attrs["history"]["cache"]["hit_days"], 1)

    def test_current_session(self):
        self.clock.return_value = datetime(2026, 12, 22, 9, 32, tzinfo=IST)
        self.load(tf=5)
        self.clock.return_value = datetime(2026, 12, 22, 9, 36, tzinfo=IST)
        frame = self.load(tf=5, completed_only=True)
        self.assertEqual(self.fetch.call_args.kwargs["start"].strftime("%H:%M"), "09:25")
        self.assertEqual(len(frame), 4)
        self.assertEqual(frame.attrs["history"]["cache"]["reused_rows"], 2)

    def test_gap_is_retried(self):
        self.fetch.side_effect = lambda **args: {"data": response(**args)["data"][1:]}
        self.load()
        self.fetch.side_effect = response
        self.load(strict=True)
        self.assertEqual(self.fetch.call_count, 2)

    def test_failed_write(self):
        with patch("breezex.history_cache.os.replace", side_effect=OSError):
            frame = self.load()
        self.assertEqual(frame.attrs["history"]["cache"]["errors"], 1)
        self.assertEqual(len(frame), 25)
