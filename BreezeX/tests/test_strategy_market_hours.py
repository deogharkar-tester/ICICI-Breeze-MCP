from datetime import date, datetime
from unittest import TestCase
from unittest.mock import patch

from breezex import CalendarUnavailableError, InvalidDateRangeError, StrategyEngine, ValidationError
from breezex import trading_calendar as cal


class StrategyHoursTests(TestCase):
    def setUp(self):
        self.bot = StrategyEngine()
        self.bot.create_strategy("Cash", "ICICIBANK")
        self.bot.create_strategy("Index", "NIFTY", exchange="INDEX")
        self.bot.start()

    def cycle(self, stamp=None):
        return self.bot.run_market_cycle(lambda draft: draft.symbol, at=stamp)

    def test_calendar_methods(self):
        self.assertIn(date(2026, 1, 26), self.bot.get_holidays(2026))
        self.assertFalse(self.bot.is_trading_day("2026-01-26"))
        self.assertEqual(self.bot.get_next_trading_day("2026-01-23"), date(2026, 1, 27))
        self.assertEqual(self.bot.get_previous_trading_day("2026-01-27"), date(2026, 1, 23))
        self.assertEqual(len(self.bot.get_trading_days_between("2026-01-23", "2026-01-27")), 2)

    def test_boundaries_and_ist(self):
        self.assertEqual(self.cycle("2026-01-27T09:14:59"), {})
        self.assertEqual(len(self.cycle("2026-01-27T03:45Z")), 2)
        self.assertEqual(len(self.cycle("2026-01-27T15:29:59")), 2)
        self.assertEqual(self.cycle("2026-01-27T15:30"), {})
        status = self.bot.get_market_status("cash", "2026-01-27T03:45Z")
        self.assertEqual(status["opens_at"], status["at"])
        self.assertEqual(status["closes_at"], datetime(2026, 1, 27, 15, 30, tzinfo=cal.IST))
        self.assertEqual(status["exchange"], "NSE")

    def test_holiday_and_weekend(self):
        for day in ("2026-01-24", "2026-01-26"):
            self.assertEqual(self.cycle(day+"T10:00"), {})
            status = self.bot.get_market_status("Index", day)
            self.assertIsNone(status["opens_at"])
            self.assertEqual(status["market_state"], "NON_TRADING_DAY")
        self.assertEqual(self.bot.get_strategy_status("Cash")["status"], "RUNNING")

    def test_special_sessions(self):
        self.assertEqual(len(self.cycle("2026-02-01T09:15")), 2)
        self.assertEqual(self.cycle("2026-11-08T14:19"), {})
        self.assertEqual(len(self.cycle("2026-11-08T14:20")), 2)

    def test_segments(self):
        self.bot.create_strategy("CAS", "SAMPLE", exchange="NSE", cas=True)
        self.bot.create_strategy("Futures", "EXAMPLE", exchange="NFO")
        self.bot.start()
        for stamp in ("2026-08-04T15:15", "2026-08-04T15:30", "2026-08-04T15:40"):
            expected = [s.name for s in self.bot.list_strategies()
                        if self.bot.is_market_open(stamp, s.exchange or "NSE", cas=s.cas)]
            self.assertEqual(list(self.cycle(stamp)), expected)

    def test_index_expiry(self):
        self.bot.create_strategy("Near", "NIFTY", exchange="NFO", index_expiry="2026-12-29")
        self.bot.create_strategy("Far", "NIFTY", exchange="NFO", index_expiry="2027-01-05")
        self.bot.start()
        self.assertEqual(list(self.cycle("2026-12-29T15:30")), ["Far"])
        status = self.bot.get_market_status("Near", "2026-12-30T11:00")
        self.assertFalse(status["eligible"])
        self.assertEqual(status["market_state"], "EXPIRED")
        self.assertEqual(self.bot.get_strategy("Near").index_expiry, date(2026, 12, 29))

    def test_unknown_calendar_and_recovery(self):
        for stamp in ("2028-01-03T10:00", "2027-10-29T10:00"):
            with self.assertRaises(CalendarUnavailableError):
                self.cycle(stamp)
        with self.assertRaises(InvalidDateRangeError):
            self.cycle("bad")
        self.assertEqual(len(self.cycle("2026-01-27T11:00")), 2)

    def test_lifecycle(self):
        stamp = "2026-01-27T10:00"
        self.bot.pause("Index")
        status = self.bot.get_market_status("Index", stamp)
        self.assertTrue(status["is_market_open"])
        self.assertFalse(status["eligible"])
        self.assertEqual(list(self.cycle(stamp)), ["Cash"])
        self.bot.stop()
        self.assertEqual(self.cycle(stamp), {})

    def test_clock_checked_per_dispatch(self):
        times = [cal._local("2026-01-27T15:29:59"), cal._local("2026-01-27T15:30")]
        with patch.object(cal, "_now", side_effect=times):
            self.assertEqual(list(self.cycle()), ["Cash"])

    def test_atomic_calendar_options(self):
        self.bot.stop()
        for opts in (dict(exchange="INDEX", cas=True), dict(cas=1),
                     dict(index_expiry="2026-01-27"), dict(exchange="NFO", index_expiry="2026-01-26")):
            with self.assertRaises(ValidationError):
                self.bot.update_strategy("Cash", **opts)
        self.assertIsNone(self.bot.get_strategy("Cash").exchange)
        self.assertTrue(self.bot.update_strategy("Cash", cas=True).cas)

    def test_manual_cycle_unrestricted(self):
        with patch.object(cal, "_now", return_value=cal._local("2026-01-26T10:00")):
            self.assertEqual(self.cycle(), {})
            self.assertEqual(len(self.bot.run_once(lambda draft: draft.name)), 2)
