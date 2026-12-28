"""Offline sample, using only the packaged NSE schedule."""
from breezex import BreezeX, CalendarUnavailableError
from breezex.trading_calendar import IST
from datetime import datetime


def main():
    now = datetime.now(IST)
    print("India time", now.isoformat(timespec="seconds"))
    print("Trading day", BreezeX.is_trading_day(now))
    print("Previous session", BreezeX.get_previous_trading_day(now))
    print("Next session", BreezeX.get_next_trading_day(now))
    for segment in ("NSE", "NFO"):
        try:
            print(segment, "scheduled open", BreezeX.is_market_open(now, segment))
        except CalendarUnavailableError as exc:
            print(exc)
    print("Trading days this month to date", len(BreezeX.get_trading_days_between(now.date().replace(day=1), now)))
    print("Named holidays including special sessions")
    for day, name in BreezeX.get_holidays(now.year).items():
        print(day, name)


if __name__ == "__main__":
    main()
