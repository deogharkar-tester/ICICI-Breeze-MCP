from datetime import date, datetime
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import pandas as pd

from breezex import BreezeX, InvalidTimeframeError, ValidationError
from breezex.trading_calendar import IST
from test_instrument_frame import fixture


class LiveCandleTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.enterContext(patch("breezex.contracts.today", return_value=date(2026, 12, 27)))
        self.t = BreezeX(api_key="a", api_secret="b", session_token="c", instrument_dir=root)
        self.enterContext(patch("breezex.api.fetch", side_effect=AssertionError("Unexpected REST")))
        self.enterContext(patch("breezex.stream._auth", return_value={}))
        socket = Mock(connected=True)
        self.enterContext(patch("breezex.stream._new_socket", return_value=socket))
        self.t.ws_connect()
        self.addCleanup(self.t.ws_disconnect)
        self.send = dict(c.args for c in socket.on.call_args_list)["stock"]
        self.day = "2026-12-28"
        self.now = self.at("09:14")
        for path in ("ticks", "trading_calendar", "stream"):
            self.enterContext(patch(f"breezex.{path}._now", side_effect=lambda: self.now))
        self.t.ws_subscribe(["NIFTY", "NIFTY 50"])

    def at(self, clock):
        return datetime.fromisoformat(self.day+"T"+clock).replace(tzinfo=IST)

    def tick(self, clock, price, quantity=None, received=None, token="4.1!NIFTY 50"):
        self.now = self.at(received or clock)
        data = [None]*(21 if token.endswith("50") else 23)
        data[0], data[2], data[-2] = token, price, self.at(clock).timestamp()
        data[-9] = quantity
        self.send(data)

    def test_ohlc_volume_and_timeframes(self):
        self.tick("09:15:10", 100, 1000)
        self.tick("09:15:20", 102, 1010)
        self.tick("09:15:05", 99, 999, received="09:15:25")
        self.tick("09:15:40", 101, 1015)
        self.tick("09:16:00", 103, 1020)
        self.tick("09:16:05", 103, 1020)
        bars = self.t.get_live_candles("NIFTY")
        self.assertEqual(bars.iloc[0][["open", "high", "low", "close"]].tolist(), [99,102,99,101])
        self.assertEqual(bars.tick_count.tolist(), [4,2])
        self.assertTrue(pd.isna(bars.volume.iloc[0]))
        self.assertEqual(bars.volume.iloc[1], 5)
        self.assertEqual(bars.is_closed.tolist(), [True,False])
        self.assertEqual(len(self.t.get_live_candles("NIFTY 50", completed_only=True)), 1)
        self.now = self.at("09:17")
        row = self.t.get_live_candles("NIFTY", "2minute", completed_only=True).iloc[0]
        self.assertEqual(row.close, 103)
        self.assertFalse(row.is_partial)
        self.assertEqual(row.timestamp.strftime("%H:%M"), "09:15")

    def test_gaps_and_late_packets(self):
        self.tick("09:15", 101, 100)
        self.tick("09:17", 104, 200)
        self.tick("09:15", 999, received="09:17:30")
        self.tick("09:19", 999, received="09:18")
        self.send(["4.1!NIFTY 50", None, 888]+[None]*18)
        self.now = self.at("09:20")
        df = self.t.get_live_candles("NIFTY", 5)
        self.assertEqual(df.attrs["ignored_ticks"], 3)
        self.assertTrue(df.is_partial.item())
        self.assertEqual(df.high.item(), 104)
        self.assertEqual(len(self.t.get_live_candles("NIFTY")), 2)
        self.assertTrue(self.t.get_live_candles("NIFTY").volume.isna().all())

    def test_session_end(self):
        self.tick("15:29:59", 100)
        self.tick("15:30", 999)
        hour = self.t.get_live_candles("NIFTY", 60, completed_only=True).iloc[0]
        self.assertTrue(hour.is_short)
        self.assertEqual(hour.timestamp.strftime("%H:%M"), "15:15")
        self.assertEqual(hour.close, 100)
        self.assertEqual(self.t.get_live_candles("NIFTY", "DAY").tick_count.item(), 1)
        self.day = "2026-12-29"
        self.now = self.at("09:10")
        self.assertTrue(self.t.get_live_candles("NIFTY").empty)
        self.tick("09:15", 98)
        self.assertEqual(self.t.get_live_candles("NIFTY").open.tolist(), [98])

    def test_expiry_cutoff(self):
        name = "NIFTY 29 DEC 2026 FUT"
        self.t.ws_subscribe(name)
        self.tick("15:40", 100, token="4.1!3")
        self.assertFalse(self.t.get_live_candles(name).empty)
        self.day = "2026-12-29"
        self.tick("15:29", 101, token="4.1!3")
        self.tick("15:30", 102, token="4.1!3")
        self.assertEqual(self.t.get_live_candles(name).close.tolist(), [101])

    def test_special_and_holiday(self):
        self.day = "2026-11-08"
        self.tick("14:19", 10)
        self.tick("14:21", 11)
        bar = self.t.get_live_candles("NIFTY", 7).iloc[0]
        self.assertEqual(bar.timestamp.strftime("%H:%M"), "14:20")
        self.day = "2026-12-25"
        self.tick("10:00", 22)
        self.assertTrue(self.t.get_live_candles("NIFTY").empty)

    def test_cleanup_and_validation(self):
        self.tick("09:15", 100)
        self.t.clear_live_cache()
        self.assertEqual(len(self.t.get_live_candles("NIFTY")), 1)
        for tf in (0, 376, True, "foo"):
            with self.assertRaises(InvalidTimeframeError):
                self.t.get_live_candles("NIFTY", tf)
        self.t.ws_unsubscribe("NIFTY")
        with self.assertRaises(ValidationError):
            self.t.get_live_candles("NIFTY")
        self.t.ws_subscribe("NIFTY")
        self.assertTrue(self.t.get_live_candles("NIFTY").empty)

    def test_volume_reset_and_mid_bucket_join(self):
        self.tick("09:15", 100, 5)
        self.tick("09:16", 100, 40)
        self.tick("09:16:01", 100, 10)
        self.assertTrue(self.t.get_live_candles("NIFTY").volume.isna().all())
        self.t.ws_unsubscribe("NIFTY")
        self.t.ws_subscribe("NIFTY")
        self.tick("09:16:10", 101, 11)
        self.now = self.at("09:17")
        self.assertTrue(self.t.get_live_candles("NIFTY").is_partial.item())

    def test_full_session(self):
        from datetime import timedelta
        prices = [1200+(i*17)%31 for i in range(1500)]
        start = self.at("09:15")
        for i, price in enumerate(prices):
            self.tick((start + timedelta(seconds=15*i)).strftime("%H:%M:%S"), price, i*5)
        self.now = self.at("15:30")
        for minutes in (1, 5, 7, 15, 60, 375):
            step = minutes*4
            bars = self.t.get_live_candles("NIFTY", minutes, completed_only=True)
            expected = []
            for i in range(0, len(prices), step):
                chunk = prices[i:i+step]
                expected.append([chunk[0], max(chunk), min(chunk), chunk[-1], len(chunk)])
            self.assertEqual(bars[["open","high","low","close","tick_count"]].values.tolist(), expected)
            self.assertFalse(bars.is_partial.any())
            self.assertEqual(bars.volume.iloc[1:].tolist(), [row[-1]*5 for row in expected[1:]])
