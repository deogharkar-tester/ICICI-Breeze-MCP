# NSE trading calendar

Run `python checks/check_calendar.py` for an offline example. These static methods are
available on BreezeX and StrategyEngine classes and instances. No credentials or cache refresh are
required when calling them on the class.

```python
from breezex import BreezeX

print(BreezeX.is_trading_day())
print(BreezeX.is_market_open())  # NSE cash continuous session
print(BreezeX.is_market_open(exchange="NFO", index_expiry="2026-12-29"))
print(BreezeX.get_previous_trading_day("2026-12-28"))
print(BreezeX.get_next_trading_day("2026-12-24"))
print(BreezeX.get_trading_days_between("2026-12-24", "2026-12-28"))
print(BreezeX.get_holidays(2027))
```

Dates accept ISO strings, date or datetime objects. Naive times are IST.
Aware timestamps are converted to Asia/Kolkata. Previous and next exclude the
input day. Ranges include both endpoints and return a list of date objects.
Named holidays are returned as a date-to-name dictionary, including holidays
on weekends and Muhurat dates. Use is_trading_day for scheduled sessions.

The schedule is bundled for 2026–2027 as checked on 27 December 2026.
It does not detect live halts, new notices or settlement holidays.
CalendarUnavailableError signals an uncovered year or pending session hours.
The 2027 Muhurat date counts as a trading day but its times are pending.
For additional years update the holiday and special-session definitions and tests.

is_market_open uses inclusive opening and exclusive closing times. It excludes
pre-open, closing auctions and post-close sessions. NSE and INDEX use the regular
09:15–15:30 window. Set cas=True for eligible NSE cash securities during the
3 August–6 December 2026 schedule with a 15:15 continuous close. NFO uses 15:30
before that period, 15:40 during it and 15:45 from 7 December 2026.
For NFO index derivatives pass index_expiry with the listed expiry date to
apply the 15:30 expiry-day close from 7 December. Do not set this flag for
stock derivatives. The 2026 Muhurat session opens at 14:20. History uses the scheduled open and segment close for resampling. Cash history
uses general hours without stock-specific CAS classification. Expiry dates come
from listed contracts.

## Exchange notices

- [2026 cash holidays](https://nsearchives.nseindia.com/content/circulars/CMTR71775.pdf) and [derivatives holidays](https://nsearchives.nseindia.com/content/circulars/FAOP71777.pdf)
- [2027 cash holidays](https://nsearchives.nseindia.com/content/circulars/CMTR78111.pdf) and [derivatives holidays](https://nsearchives.nseindia.com/content/circulars/FAOP78112.pdf)
- [January municipal elections](https://nsearchives.nseindia.com/content/circulars/CMTR72260.pdf) and [February Budget session](https://nsearchives.nseindia.com/content/circulars/CMTR72349.pdf)
- [2026 Muhurat cash](https://nsearchives.nseindia.com/content/circulars/CMTR76941.pdf) and [derivatives](https://nsearchives.nseindia.com/content/circulars/FAOP76940.pdf)
- [August schedule](https://nsearchives.nseindia.com/web/mediaattachment/2026-10/FAQs_on_Closing_Auction_Session_CAS_in_the_CM_and_changes_in_FO_Segment_ver3_20261023220345.pdf) and [December changes](https://nsearchives.nseindia.com/web/mediaattachment/2026-11/FAQs_for_CM_and_FO_FOR_CAS_2.0_20261109152618.pdf)
