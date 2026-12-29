from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import pandas as pd

from breezex import BacktestEngine, BreezeX, ValidationError
from tests.test_history_cache import response


def sample(times=None):
    if times is None:
        times = pd.date_range("2026-01-05 09:15", periods=5, freq="5min")
    return pd.DataFrame(dict(timestamp=times, open=10, high=12, low=8, close=11, volume=100))


class BacktestDataTests(TestCase):
    def setUp(self):
        self.bt = BacktestEngine()
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("breezex.trading_calendar._now", return_value=pd.Timestamp(
            "2026-12-27 15:00", tz="Asia/Kolkata")))

    def test_preparation_and_reset(self):
        self.assertIsNone(self.bt.backtest_data)
        data = sample().iloc[::-1]
        original = data.copy()
        result = self.bt.prepare_backtest_data(data, 5, warmup_bars=2)
        pd.testing.assert_frame_equal(data, original)
        self.assertFalse(result.attrs["validation"]["ordered"])
        self.assertTrue(result.timestamp.is_monotonic_increasing)
        self.assertEqual(result.is_warmup.tolist(), [True, True, False, False, False])
        self.assertEqual(self.bt.ema(result, 3).iloc[2], 11)
        result.loc[0, "close"] = 0
        self.bt.reset_backtest()
        self.assertEqual(self.bt.backtest_data.close.iloc[0], 11)
        self.assertTrue(self.bt.backtest_data.is_complete.all())

    def test_gap_and_duplicate_report(self):
        data = sample().iloc[[0, 0, 2, 4]]
        report = self.bt.validate_backtest_data(data, 5)
        self.assertEqual(report["missing_by_date"], {"2026-01-05": 2})
        self.assertEqual(report["duplicates"], 1)
        self.assertFalse(report["valid"])
        with self.assertRaises(ValidationError):
            self.bt.prepare_backtest_data(data, 5, strict=False)
        data = data.iloc[1:]
        with self.assertRaises(ValidationError):
            self.bt.prepare_backtest_data(data, 5)
        self.assertEqual(len(self.bt.prepare_backtest_data(data, 5, strict=False)), 3)

    def test_csv_and_utc_index(self):
        data = sample().set_index("timestamp").tz_localize("Asia/Kolkata").tz_convert("UTC")
        result = self.bt.prepare_backtest_data(data, 5)
        path = self.root / "prices.csv"
        data.rename_axis("Datetime").to_csv(path)
        with patch("socket.socket.connect", side_effect=AssertionError("Network")):
            pd.testing.assert_frame_equal(self.bt.load_csv(path, 5), result)
        self.assertEqual(result.timestamp.iloc[0], pd.Timestamp("2026-01-05 09:15"))
        for content in ("", "open,open,close\n1,1,1"):
            path.write_text(content)
            with self.assertRaises(ValidationError):
                self.bt.load_csv(path)

    def test_calendar_and_full_missing_session(self):
        data = sample(["2026-01-23", "2026-01-27"])
        self.assertTrue(self.bt.validate_backtest_data(data, "DAY")["valid"])
        report = self.bt.validate_backtest_data(sample(["2026-01-23", "2026-01-28"]), "DAY")
        self.assertEqual(report["missing_by_date"], {"2026-01-27": 1})
        with self.assertRaises(ValidationError):
            self.bt.prepare_backtest_data(sample(["2026-01-26"]), "DAY")
        self.assertEqual(self.bt.validate_backtest_data(sample(["2025-01-06"]), "DAY")
                         ["weekday_only_years"], [2025])

    def test_special_and_short_session(self):
        bars = self.bt.prepare_backtest_data(sample(["2026-11-08 14:20", "2026-11-08 15:20"]), 60)
        self.assertEqual(bars.candle_end.iloc[-1], pd.Timestamp("2026-11-08 15:30"))
        nfo = sample(["2026-12-22 15:15"])
        self.assertEqual(self.bt.prepare_backtest_data(nfo, 60, exchange="NFO").candle_end.iloc[0],
                         pd.Timestamp("2026-12-22 15:45"))
        self.assertEqual(self.bt.prepare_backtest_data(nfo, 60, exchange="NFO",
                         index_expiry="2026-12-22").candle_end.iloc[0], pd.Timestamp("2026-12-22 15:30"))

    def test_rejected_data_preserves_state(self):
        data = sample()
        original = self.bt.prepare_backtest_data(data, 5)
        for bad in (data.drop(columns="close"), data.assign(close=99), data.assign(volume=-1),
                    data.assign(open=float("nan")), data.assign(is_partial=True),
                    data.assign(is_complete=False), data.assign(is_closed=False),
                    data.assign(symbol=["A", "A", "B", "B", "B"]), data.assign(timestamp="2026-01-35 09:15"),
                    sample(["2026-01-05 09:16"]), sample(["2026-12-28 09:15"]),
                    data.assign(candle_end=data.timestamp), data.iloc[:0]):
            with self.assertRaises(ValidationError):
                self.bt.prepare_backtest_data(bad, 5)
        for warmup in (5, -1, True, 2.5):
            with self.assertRaises(ValidationError):
                self.bt.prepare_backtest_data(data, 5, warmup_bars=warmup)
        pd.testing.assert_frame_equal(self.bt.backtest_data, original)

    def test_real_history_adapter_and_disk_cache(self):
        client = BreezeX(api_key="dummy", api_secret="dummy", session_token="dummy",
                         instrument_dir=self.root, auto_refresh=False)
        args = ("NIFTY", "INDEX", 15, "2026-12-22", "2026-12-22")
        with patch("breezex.api.history", side_effect=response) as fetch:
            first = self.bt.load_historical_data(*args, client=client, warmup_bars=2)
            second = self.bt.load_historical_data(*args, client=client, warmup_bars=2)
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(len(first), 25)
            pd.testing.assert_frame_equal(first, second)
            self.assertEqual(second.attrs["history"]["cache"]["hit_days"], 1)
            self.bt.load_historical_data(*args, client=client, refresh_cache=True)
            self.assertEqual(fetch.call_count, 2)

    def test_prefetch_validation(self):
        client = Mock()
        for kwargs in ({"warmup_bars": -1}, {"use_cache": 1}, {"include_quality": False}):
            with self.assertRaises(ValidationError):
                self.bt.load_historical_data("NIFTY", "INDEX", 5, "2026-01-01", "2026-01-02",
                                             client=client, **kwargs)
        client.get_long_term_historical_data.assert_not_called()
