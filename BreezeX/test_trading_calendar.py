from datetime import date, datetime
from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, CalendarUnavailableError, InvalidDateRangeError, ValidationError
from breezex import trading_calendar as cal
from breezex.instrument_cache import _current


class CalendarTests(TestCase):
    def test_named_holidays(self):
        self.assertIn(date(2026, 1, 15), BreezeX.get_holidays(2026))
        self.assertFalse(BreezeX.is_trading_day("2026-01-15"))
        self.assertFalse(BreezeX.is_trading_day("2027-03-26"))
        self.assertFalse(BreezeX.is_trading_day("2026-12-27"))
        self.assertTrue(BreezeX.is_trading_day("2026-12-28"))
        self.assertEqual(len(BreezeX.get_holidays(2027)), 19)

    def test_ist_and_boundaries(self):
        with patch.object(cal, "_now", return_value=datetime(2026, 12, 24, 10, tzinfo=cal.IST)):
            self.assertTrue(BreezeX.is_market_open())
            self.assertTrue(BreezeX.is_trading_day())
            self.assertEqual(len(BreezeX.get_holidays()), 20)
        self.assertFalse(cal.is_market_open("2026-12-24T09:14:59"))
        self.assertTrue(cal.is_market_open("2026-12-24T03:45:00Z"))
        self.assertFalse(cal.is_market_open("2026-12-24T15:30"))
        self.assertFalse(cal.is_trading_day("2026-12-24T19:00Z"))

    def test_holiday_gap(self):
        before, after = date(2026, 12, 24), date(2026, 12, 28)
        self.assertEqual(cal.get_next_trading_day(before), after)
        self.assertEqual(cal.get_previous_trading_day(after), before)
        self.assertEqual(cal.get_trading_days_between(before, after), [before, after])
        self.assertEqual(cal.get_trading_days_between("2026-12-25", "2026-12-27"), [])

    def test_cross_year(self):
        self.assertEqual(cal.get_next_trading_day("2026-12-31"), date(2027, 1, 1))
        self.assertEqual(cal.get_previous_trading_day("2027-01-01"), date(2026, 12, 31))

    def test_special_sessions(self):
        self.assertTrue(cal.is_market_open("2026-02-01T09:15"))
        self.assertEqual(cal.get_next_trading_day("2026-01-30"), date(2026, 2, 1))
        self.assertFalse(cal.is_market_open("2026-11-08T14:19"))
        self.assertTrue(cal.is_market_open("2026-11-08T14:20"))
        self.assertFalse(cal.is_market_open("2026-11-08T15:15", cas=True))
        self.assertTrue(cal.is_market_open("2026-11-08T15:39", "NFO"))
        self.assertFalse(cal.is_market_open("2026-11-08T15:40", "NFO"))
        self.assertTrue(cal.is_trading_day("2027-10-29"))
        with self.assertRaises(CalendarUnavailableError):
            cal.is_market_open("2027-10-29T10:00")

    def test_derivatives(self):
        self.assertFalse(cal.is_market_open("2026-07-31T15:31", "NFO"))
        self.assertTrue(cal.is_market_open("2026-08-03T15:31", "NFO"))
        self.assertFalse(cal.is_market_open("2026-12-04T15:40", "NFO"))
        self.assertTrue(cal.is_market_open("2026-12-07T15:44", "NFO"))
        self.assertFalse(cal.is_market_open("2026-12-07T15:45", "NFO"))
        self.assertFalse(cal.is_market_open("2026-12-29T15:30", "NFO", index_expiry="2026-12-29"))
        self.assertTrue(cal.is_market_open("2026-12-29T15:30", "NFO", index_expiry="2027-01-05"))

    def test_invalid(self):
        with self.assertRaises(CalendarUnavailableError):
            cal.is_trading_day("2028-01-03")
        with self.assertRaises(InvalidDateRangeError):
            cal.get_trading_days_between("2026-04-01", "2026-02-01")
        with self.assertRaises(InvalidDateRangeError):
            cal.is_trading_day("not a date")
        with self.assertRaises(ValidationError):
            cal.is_market_open(exchange="MCX")

    def test_cache_boundary(self):
        def fresh(download, now):
            return _current({"downloaded_utc": download + "T02:30:00Z"},
                            datetime.fromisoformat(now).replace(tzinfo=cal.IST))
        self.assertTrue(fresh("2026-12-24", "2026-12-28T07:59"))
        self.assertFalse(fresh("2026-12-24", "2026-12-28T08:00"))
        self.assertFalse(fresh("2026-01-30", "2026-02-01T08:00"))
