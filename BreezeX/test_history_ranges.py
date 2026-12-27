from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from datetime import datetime

from breezex import (BreezeX, api, IncompleteHistoryError, NetworkError,
                     InvalidResponseError, ValidationError)
from breezex.trading_calendar import IST


def bar(day, price=1, clock="09:15:00"):
    return dict(datetime=f"2026-12-{day} {clock}", open=1, low=1, high=2,
                close=price, volume="10")


class HistoryRanges(TestCase):
    def setUp(self):
        self.t = BreezeX(api_key="a", api_secret="b", session_token="c", auto_refresh=False,
                         instrument_dir=self.enterContext(TemporaryDirectory()))
        self.fetch = self.enterContext(patch.object(api, "history"))
        self.enterContext(patch("breezex.trading_calendar._now",
                                return_value=datetime(2026, 12, 27, tzinfo=IST)))

    def history(self, tf=1, **kwargs):
        return self.t.get_long_term_historical_data("NIFTY", "INDEX", tf,
                                                    "2026-12-22", "2026-12-27", **kwargs)

    def test_overlap_clipping_and_sorting(self):
        self.fetch.side_effect = [{"data": [bar(23), bar(21), bar(22), bar(22)]},
                                  {"data": [bar(24), bar(23, "1"), bar(25)]}]
        df = self.history(2)
        self.assertEqual(df.timestamp.dt.day.tolist(), [22, 23, 24])
        self.assertEqual(df.volume.tolist(), [10, 10, 10])
        self.assertEqual(df.attrs["history"]["duplicates_removed"], 2)
        self.assertEqual([(call.kwargs["start"].day, call.kwargs["end"].day)
                          for call in self.fetch.call_args_list], [(22, 23), (23, 24)])

    def test_conflict(self):
        self.fetch.side_effect = [{"data": [bar(23)]}, {"data": [bar(23, 2)]}]
        with self.assertRaises(IncompleteHistoryError):
            self.history()

    def test_interrupt(self):
        self.fetch.side_effect = [{"data": [bar(22), bar(23)]}, NetworkError("offline")]
        with self.assertRaises(NetworkError) as caught:
            self.history()
        self.assertEqual(caught.exception.resume_from, "2026-12-23")
        self.assertEqual(caught.exception.partial_data.timestamp.dt.day.tolist(), [22])

    def test_missing_daily(self):
        self.fetch.return_value = {"data": [bar(22), bar(24)]}
        self.assertEqual(self.history("DAY").attrs["history"]["missing_by_date"],
                         {"2026-12-23": 1})
        with self.assertRaises(IncompleteHistoryError):
            self.history("DAY", strict=True)

    def test_empty_and_holidays(self):
        self.fetch.return_value = {"data": []}
        frame = self.history(5)
        self.assertTrue(frame.empty)
        self.assertEqual(sum(frame.attrs["history"]["missing_by_date"].values()), 225)
        closed = self.t.get_long_term_historical_data("NIFTY", "INDEX", 1,
                                                     "2026-12-25", "2026-12-27", strict=True)
        self.assertEqual(closed.attrs["history"]["requests"], 0)
        self.fetch.assert_called_once()

    def test_invalid(self):
        with self.assertRaises(ValidationError):
            self.history(strict="no")
        self.fetch.return_value = {"data": [bar(22, "NaN")]}
        with self.assertRaises(InvalidResponseError):
            self.history(5)
