from concurrent.futures import ThreadPoolExecutor
from datetime import time
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from breezex import CalendarUnavailableError, StrategyEngine, ValidationError
from breezex import trading_calendar as cal


class ScheduleTests(TestCase):
    def setUp(self):
        self.bot = StrategyEngine()
        self.bot.create_strategy("A", "NIFTY", exchange="INDEX")
        self.bot.create_strategy("B", "BANKNIFTY", exchange="INDEX")

    def pending(self, clock, day="2026-01-27"):
        return self.bot.run_pending(lambda s: s.symbol, at=day + "T" + clock)

    def test_fixed_times(self):
        opts = self.bot.schedule_strategy("a", times=["14:00", "09:30", time(9, 30)])
        self.assertEqual(opts["times"], (time(9, 30), time(14)))
        opts.clear()
        self.assertEqual(self.pending("09:30"), {})
        self.bot.start()
        self.assertEqual(self.pending("04:00Z"), {"A": "NIFTY"})
        self.assertEqual(self.pending("09:30:59"), {})
        self.assertEqual(self.pending("14:00"), {"A": "NIFTY"})
        self.assertEqual(self.pending("09:30"), {})
        self.assertEqual(self.pending("09:30", "2026-01-28"), {"A": "NIFTY"})

    def test_interval(self):
        self.bot.schedule_strategy("A", interval_minutes=7, start_time="09:30", end_time="09:51")
        self.bot.start()
        for stamp, expected in [("09:29", False), ("09:30:59", True), ("09:38", False),
                                ("09:44", True), ("09:51", False)]:
            self.assertEqual(bool(self.pending(stamp)), expected)

    def test_exchange_boundaries(self):
        self.bot.schedule_strategy("A", interval_minutes=10)
        self.bot.start()
        self.assertFalse(self.pending("09:15", "2026-01-26"))
        self.assertTrue(self.pending("09:15"))
        self.assertFalse(self.pending("14:10", "2026-11-08"))
        self.assertTrue(self.pending("14:20", "2026-11-08"))
        self.assertFalse(self.pending("15:30", "2026-11-08"))
        with self.assertRaises(CalendarUnavailableError):
            self.pending("10:00", "2028-01-03")

    def test_lifecycle(self):
        self.bot.schedule_strategy("A", times="09:15")
        self.bot.start()
        self.bot.pause("A")
        self.assertFalse(self.pending("09:15"))
        self.bot.resume("A")
        self.assertTrue(self.pending("09:15"))
        self.bot.stop()
        self.bot.clear_strategy_schedule("A")
        self.assertIsNone(self.bot.get_strategy_schedule("A"))
        self.bot.schedule_strategy("A", interval_minutes=1)
        self.bot.start()
        self.assertFalse(self.pending("09:15"))
        self.assertTrue(self.pending("09:16"))

    def test_edits(self):
        opts = self.bot.schedule_strategy("A", times="10:00")
        self.bot.schedule_strategy("A", times=[time(10)])
        self.assertEqual(self.bot.get_strategy_status("A")["revision"], 2)
        self.bot.start()
        with self.assertRaises(ValidationError):
            self.bot.clear_strategy_schedule("A")
        with self.assertRaises(ValidationError):
            self.bot.schedule_strategy("A", times="11:00")
        self.assertEqual(self.bot.get_strategy_schedule("A"), opts)
        self.bot.stop()
        self.bot.register_strategy(self.bot.unregister_strategy("A"))
        self.assertIsNone(self.bot.get_strategy_schedule("A"))

    def test_bad_settings(self):
        for kw in [{}, dict(times=[]), dict(times="24:00"), dict(times=[None]),
                   dict(times="09:30", interval_minutes=2), dict(interval_minutes=True),
                   dict(interval_minutes=0), dict(interval_minutes=1.2),
                   dict(interval_minutes=5, start_time="10:00", end_time="09:15")]:
            with self.subTest(**kw), self.assertRaises(ValidationError):
                self.bot.schedule_strategy("A", **kw)
        self.assertIsNone(self.bot.get_strategy_schedule("A"))
        for value in (False, 0, 61, float("nan")):
            with self.assertRaises(ValidationError):
                self.bot.run_scheduler(print, poll_seconds=value)

    def test_error_claim_and_cleanup(self):
        self.bot.schedule_strategy("A", interval_minutes=1)
        self.bot.start()
        def fail(strategy):
            raise RuntimeError("failed")
        with patch.object(cal, "_now", return_value=cal._local("2026-01-27T09:15")):
            with self.assertRaisesRegex(RuntimeError, "failed"):
                self.bot.run_scheduler(fail)
        self.assertFalse(self.pending("09:15"))
        self.assertTrue(self.pending("09:16"))

    def test_poll_and_stop(self):
        for name in ("A", "B"):
            self.bot.schedule_strategy(name, interval_minutes=1)
        self.bot.start()
        seen = []
        def process(strategy):
            seen.append(strategy.name)
            self.bot.stop_scheduler()
        with patch.object(cal, "_now", side_effect=[cal._local("2026-01-27T09:15")]):
            self.bot.run_scheduler(process, poll_seconds=.01)
        self.assertEqual(seen, ["A"])
        self.assertEqual(self.pending("09:15"), {"B": "BANKNIFTY"})

    def test_concurrent_scheduler(self):
        self.bot.schedule_strategy("A", interval_minutes=1)
        self.bot.start()
        entered = Event()
        with patch.object(cal, "_now", return_value=cal._local("2026-01-27T09:15")), ThreadPoolExecutor(1) as pool:
            task = pool.submit(self.bot.run_scheduler, lambda s: entered.set(), poll_seconds=60)
            try:
                self.assertTrue(entered.wait(3))
                with self.assertRaises(ValidationError):
                    self.bot.run_scheduler(print)
                with self.assertRaises(ValidationError):
                    self.bot.run_once(print)
            finally:
                self.bot.stop_scheduler()
            task.result(timeout=3)

    def test_unscheduled_manual(self):
        self.bot.start()
        self.assertFalse(self.pending("09:15"))
        self.assertEqual(len(self.bot.run_market_cycle(lambda s: s, at="2026-01-27T09:15")), 2)
