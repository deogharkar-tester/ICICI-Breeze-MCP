"""Scheduled NSE cash and equity derivatives sessions. Sources in CALENDAR.md."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .exceptions import InvalidDateRangeError, ValidationError, CalendarUnavailableError

IST = ZoneInfo("Asia/Kolkata")
DAY = timedelta(days=1)
_HOLIDAYS = {
    2026: {
        "01-15": "Maharashtra municipal elections", "01-26": "Republic Day",
        "02-15": "Mahashivratri", "03-03": "Holi", "03-21": "Id-Ul-Fitr",
        "03-26": "Ram Navami", "03-31": "Mahavir Jayanti", "04-03": "Good Friday",
        "04-14": "Ambedkar Jayanti", "05-01": "Maharashtra Day", "05-28": "Bakri Id",
        "06-26": "Muharram", "08-15": "Independence Day", "09-14": "Ganesh Chaturthi",
        "10-02": "Gandhi Jayanti", "10-20": "Dussehra", "11-08": "Diwali (Muhurat session)",
        "11-10": "Diwali Balipratipada", "11-24": "Guru Nanak Jayanti", "12-25": "Christmas",
    },
    2027: {
        "01-26": "Republic Day", "03-06": "Mahashivratri", "03-10": "Id-Ul-Fitr",
        "03-22": "Holi", "03-26": "Good Friday", "04-14": "Ambedkar Jayanti",
        "04-15": "Ram Navami", "04-19": "Mahavir Jayanti", "05-01": "Maharashtra Day",
        "05-17": "Bakri Id", "06-16": "Muharram", "08-15": "Independence Day",
        "09-04": "Ganesh Chaturthi", "10-02": "Gandhi Jayanti", "10-09": "Dussehra",
        "10-29": "Diwali (Muhurat session)", "10-30": "Diwali Balipratipada",
        "11-14": "Guru Nanak Jayanti", "12-25": "Christmas",
    },
}
_SPECIAL = {date(2026, 2, 1), date(2026, 11, 8), date(2027, 10, 29)}


def _ist_time(value):
    if value is None:
        return None
    if (isinstance(value, str) and len(value) == 5 and value[2] == ":"
            and value[:2].isdigit() and value[3:].isdigit()):
        try:
            value = time(int(value[:2]), int(value[3:]))
        except ValueError:
            pass
    if not isinstance(value, time) or value.tzinfo is not None or value.second or value.microsecond:
        raise ValidationError("Supply an IST time in HH:MM format.")
    return value


def _now():
    return datetime.now(IST)


def _local(value):
    if value is None:
        return _now()
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            raise InvalidDateRangeError("Use an ISO date or datetime.") from None
    if isinstance(value, datetime):
        return value.astimezone(IST) if value.utcoffset() is not None else value.replace(tzinfo=IST)
    if isinstance(value, date):
        return datetime.combine(value, time(), IST)
    raise InvalidDateRangeError("Supply a date or datetime.")


def _require(year):
    if year not in _HOLIDAYS:
        raise CalendarUnavailableError("NSE calendar covers 2026 and 2027 only.")


def get_holidays(year=None):
    """Return named exchange holidays (including weekends and Muhurat dates)."""
    year = _now().year if year is None else year
    if type(year) is not int:
        raise InvalidDateRangeError("Supply a four-digit year as an integer.")
    _require(year)
    return {date.fromisoformat(f"{year}-{md}"): name for md, name in _HOLIDAYS[year].items()}


def is_trading_day(day=None):
    """Whether the exchange schedules any live trading session that date."""
    d = _local(day).date()
    _require(d.year)
    return d in _SPECIAL or (d.weekday() < 5 and d.isoformat()[5:] not in _HOLIDAYS[d.year])


def cache_day(d):
    # Cache maintenance can safely refresh on extra weekdays outside known years.
    return is_trading_day(d) if d.year in _HOLIDAYS else d.weekday() < 5


def is_market_open(at=None, exchange="NSE", *, index_expiry=None, cas=False):
    """Normal continuous trading only. Pass the actual index contract expiry for NFO."""
    when = _local(at)
    d = when.date()
    segment = str(exchange).upper()
    if segment not in ("NSE", "NFO", "INDEX") or type(cas) is not bool:
        raise ValidationError("Use NSE, INDEX or NFO and a boolean cas flag.")
    if (cas and segment != "NSE") or (index_expiry is not None and segment != "NFO"):
        raise ValidationError("Use cas for NSE stocks and index_expiry for NFO index contracts.")
    expiry = _local(index_expiry).date() if index_expiry is not None else None
    if not is_trading_day(d) or (expiry and d > expiry):
        return False
    if d == date(2027, 10, 29):
        raise CalendarUnavailableError("2027 Muhurat session hours are pending.")
    opening = session_open(d)
    return opening <= when.time() < session_close(d, segment, expiry, cas)


def session_open(d):
    return time(14, 20) if d == date(2026, 11, 8) else time(9, 15)


def session_close(d, segment, expiry=None, cas=False):
    """Scheduled end of continuous trading for a known trading date."""
    if d == date(2027, 10, 29):
        raise CalendarUnavailableError("2027 Muhurat session hours are pending.")
    close = time(15, 30)
    if date(2026, 8, 3) <= d < date(2026, 12, 7):
        if segment == "NFO":
            close = time(15, 40)
        elif cas:
            close = time(15, 15)
    elif d >= date(2026, 12, 7) and segment == "NFO" and expiry != d:
        close = time(15, 45)
    return close


def _adjacent(day, step):
    d = _local(day).date()
    _require(d.year)
    while True:
        d += step
        if is_trading_day(d):
            return d


def get_previous_trading_day(day=None):
    return _adjacent(day, -DAY)


def get_next_trading_day(day=None):
    return _adjacent(day, DAY)


def get_trading_days_between(start_date, end_date):
    """Ordered dates including both endpoints when they are trading days."""
    if start_date is None or end_date is None:
        raise InvalidDateRangeError("Both dates are required.")
    start, end = _local(start_date).date(), _local(end_date).date()
    if start > end:
        raise InvalidDateRangeError("Start date must not follow end date.")
    _require(start.year)
    _require(end.year)
    return [start + i * DAY for i in range((end - start).days + 1)
            if is_trading_day(start + i * DAY)]


class TradingCalendarMixin:
    is_trading_day = staticmethod(is_trading_day)
    is_market_open = staticmethod(is_market_open)
    get_holidays = staticmethod(get_holidays)
    get_previous_trading_day = staticmethod(get_previous_trading_day)
    get_next_trading_day = staticmethod(get_next_trading_day)
    get_trading_days_between = staticmethod(get_trading_days_between)
