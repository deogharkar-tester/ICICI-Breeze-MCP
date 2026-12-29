from datetime import date, datetime
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import pandas as pd

from breezex import BreezeX, InvalidTimeframeError, ValidationError
from breezex.trading_calendar import IST
from checks._fixtures import fixture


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

    def test_indicator_alignment_on_streamed_candles(self):
        self.tick("09:15:01", 100, 1000)
        self.tick("09:16:01", 102, 1020)
        self.tick("09:17:01", 99, 1030)
        bars = self.t.get_live_candles("NIFTY")
        closed = self.t.calculate_indicator(bars, "CHANGE", completed_only=True)
        self.assertEqual(closed.dropna().tolist(), [2])
        self.assertTrue(pd.isna(closed.iloc[-1]))
        self.assertEqual(self.t.calculate_indicator(bars, "CHANGE").iloc[-1], -3)

    def test_volume_indicators_with_unknown_initial_volume(self):
        self.tick("09:15:01", 100, 1000)
        self.tick("09:16:01", 102, 1020)
        self.tick("09:17:01", 99, 1030)
        bars = self.t.get_live_candles("NIFTY")
        self.assertTrue(pd.isna(self.t.vwap(bars).iloc[0]))
        self.assertEqual(self.t.vwap(bars, completed_only=True).dropna().tolist(), [102])
        self.assertEqual(self.t.obv(bars).dropna().tolist(), [20, 10])
        self.assertEqual(self.t.volume_sma(bars, 2).dropna().tolist(), [15])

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

    def test_live_indicator_snapshot(self):
        self.assertIsNone(self.t.get_latest_indicator("NIFTY", "sma", period=2))
        self.tick("09:15:01", 100)
        self.tick("09:16:01", 102)
        closed = self.t.get_latest_indicator("NIFTY", "sma", period=2)
        self.assertTrue(pd.isna(closed["values"]["SMA"]))
        live = self.t.get_latest_indicator("NIFTY", "sma", period=2, completed_only=False)
        self.assertFalse(live["is_closed"])
        self.assertEqual(live["values"], {"SMA": 101})
        self.now = self.at("09:17")
        result = self.t.get_live_indicator("NIFTY", "donchian_channel", period=2)
        self.assertEqual(result.DC_UPPER.tolist()[-1], 102)
        self.assertEqual(self.t.get_latest_indicator("NIFTY", "hl2", 2)["values"], {"HL2": 101})

    def test_indicator_notifications(self):
        from queue import Queue
        events, ticks = Queue(), Queue()
        self.t.set_tick_callback(ticks.put)
        handle = self.t.subscribe_indicator("NIFTY", "sma", events.put, period=2)
        self.tick("09:15:01", 100)
        self.tick("09:16:01", 102)
        self.assertTrue(pd.isna(events.get(timeout=2)["values"]["SMA"]))
        self.assertEqual(ticks.get(timeout=2)["ltp"], 100)
        self.tick("09:16:02", 104)
        self.now = self.at("09:17")
        event = events.get(timeout=3)
        self.assertEqual(event["values"], {"SMA": 102})
        self.assertEqual(event["candle_end"], pd.Timestamp("2026-12-28 09:17"))
        self.assertTrue(self.t.unsubscribe_indicator(handle))
        self.assertFalse(self.t.unsubscribe_indicator(handle))
        self.assertEqual(len(self.t.get_live_candles("NIFTY")), 2)

    def test_indicator_callback_failure_and_no_replay(self):
        from queue import Queue
        events = Queue()
        self.tick("09:15:01", 99)
        self.tick("09:16:01", 100)
        self.t.subscribe_indicator("NIFTY", "hl2", Mock(side_effect=RuntimeError()))
        self.t.subscribe_indicator("NIFTY", "hl2", events.put)
        self.tick("09:17:01", 101)
        self.assertEqual(events.get(timeout=2)["values"], {"HL2": 100})
        self.assertEqual(self.t.get_tick_stats()["callback_errors"], 1)
        self.t.ws_unsubscribe("NIFTY 50")
        self.assertFalse(self.t._stream.ticks.watches)

    def test_live_indicator_validation_and_cleanup(self):
        for name, key, callback in [("NIFTY", "invalid", print), ("NIFTY", "ema", None),
                                    ("RELIANCE", "ema", print)]:
            with self.assertRaises(ValidationError):
                self.t.subscribe_indicator(name, key, callback)
        handle = self.t.subscribe_indicator("NIFTY", "rsi", Mock())
        worker = self.t._stream.ticks.indicator_worker
        self.t.ws_disconnect()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertFalse(self.t.unsubscribe_indicator(handle))

    def test_partial_indicator_skipped(self):
        self.tick("09:15:01", 100)
        self.tick("09:17:01", 103)
        self.now = self.at("09:19")
        self.assertIsNone(self.t.get_latest_indicator("NIFTY", "hl2", 2))
        self.assertTrue(self.t.get_latest_indicator("NIFTY", "hl2", 2, completed_only=False)["is_partial"])

    def test_final_short_bar_without_next_tick(self):
        from queue import Queue
        events = Queue()
        self.t.subscribe_indicator("NIFTY", "hl2", events.put, timeframe=60)
        for minute in range(15, 30):
            self.tick(f"15:{minute}", minute)
        self.now = self.at("15:30")
        event = events.get(timeout=3)
        self.assertEqual(event["candle_end"], pd.Timestamp("2026-12-28 15:30"))
        self.assertEqual(event["values"]["HL2"], 22)

    def test_indicator_survives_automatic_reconnect(self):
        from queue import Queue
        from threading import Event
        self.t.ws_disconnect()
        old, new = Mock(connected=True), Mock(connected=True)
        ready = Event()
        new.emit.side_effect = lambda *args: ready.set()
        events = Queue()
        with patch("breezex.stream._new_socket", side_effect=[old, new]):
            self.t.ws_connect(auto_reconnect=True, retry_delay=.01)
            self.t.ws_subscribe("NIFTY")
            handle = self.t.subscribe_indicator("NIFTY", "hl2", events.put)
            old.connected = False
            dict(c.args for c in old.on.call_args_list)["disconnect"]()
            self.assertTrue(ready.wait(2))
            self.assertTrue(self.t.is_ws_connected())
            self.send = dict(c.args for c in new.on.call_args_list)["stock"]
            self.tick("09:15:01", 105)
            self.tick("09:16:01", 106)
            self.assertEqual(events.get(timeout=2)["values"], {"HL2": 105})
            self.assertTrue(self.t.unsubscribe_indicator(handle))

    def test_historical_and_live_indicator_parity(self):
        rows = []
        for i in range(30):
            stamp = f"09:{15+i:02d}:00"
            price = 100 + i % 7
            self.tick(stamp, price, 1000 + i * 10)
            rows.append(dict(datetime=f"{self.day} {stamp}", open=price, high=price,
                             low=price, close=price, volume=10))
        self.now = self.at("09:45")
        with patch("breezex.api.history", return_value={"data": rows}):
            history = self.t.get_long_term_historical_data(
                "NIFTY", "INDEX", 1, self.day, self.day, include_quality=True, completed_only=True)
        expected = self.t.calculate_mtf_indicators(history, [5], {"ema": [3]})[5]
        actual = self.t.get_live_indicator("NIFTY", "ema", timeframe=5, period=3).rename(columns={"EMA": "EMA_3"})
        self.assertEqual(len(actual), 6)
        for key in ("open", "high", "low", "close", "EMA_3"):
            pd.testing.assert_series_equal(actual[key], expected[key], check_dtype=False)
        self.assertEqual(actual.candle_end.tolist(), expected.candle_end.tolist())
