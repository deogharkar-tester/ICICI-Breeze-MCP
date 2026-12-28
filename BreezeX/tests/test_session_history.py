from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, api


class HistoryHours(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.client = BreezeX(api_key="a", api_secret="b", session_token="c",
                              instrument_dir=root, auto_refresh=False)
        self.history = self.enterContext(patch.object(api, "history"))

    def bars(self, symbol, day, expiry, times, tf=5):
        self.history.return_value = {"data": [
            dict(datetime=f"{day} {t}", open=1, high=2, low=1, close=2, volume=1) for t in times]}
        return self.client.get_long_term_historical_data(symbol, "NFO", tf, day, day, expiry=expiry)

    def test_extended_hours(self):
        df = self.bars("NIFTY", "2026-12-24", "2026-12-29", ["15:25","15:30","15:35","15:40","15:45"])
        self.assertEqual(len(df), 4)
        self.assertEqual(self.history.call_args.kwargs["end"].strftime("%H:%M:%S"), "15:44:59")

    def test_expiring_index_and_stock(self):
        for symbol, count in (("NIFTY", 1), ("RELIND", 2)):
            df = self.bars(symbol, "2026-12-29", "2026-12-29", ["15:25","15:30"])
            self.assertEqual(len(df), count)

    def test_special_sunday(self):
        df = self.bars("NIFTY", "2026-11-08", "2026-12-29", ["14:15","14:20","14:25","15:40"], 10)
        self.assertEqual(df.volume.tolist(), [2])
        self.assertEqual(df.timestamp.iloc[0].strftime("%H:%M"), "14:20")
