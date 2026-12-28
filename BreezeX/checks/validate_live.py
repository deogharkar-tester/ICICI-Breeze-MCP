"""Explicit live smoke test. Prints only check names and sanitized statuses."""
import argparse
import sys
import time

import pandas as pd
from breezex import BreezeX, BreezeXError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session-date", required=True, help="Completed NSE session YYYY-MM-DD")
    parser.add_argument("--expiry", required=True, help="Listed NIFTY expiry YYYY-MM-DD")
    parser.add_argument("--accounts", action="store_true", help="Also test read-only account calls")
    args = parser.parse_args()
    t = BreezeX(max_retries=0)
    status = t.get_session_status()
    print("session", status["status"])
    if not status["connected"]:
        return 1
    failed = []

    def check(name, test):
        try:
            result = "pass" if test() else "unexpected_result"
        except BreezeXError as exc:
            result = exc.status
        except Exception:
            result = "unexpected_error"
        print(name, result)
        if result != "pass":
            failed.append(name)

    def history(tf):
        df = t.get_long_term_historical_data("NIFTY", "INDEX", tf, args.session_date, args.session_date)
        expected = {"5": 75, "60": 7, "DAY": 1}
        return (len(df) == expected[tf] and df.timestamp.is_monotonic_increasing
                and df.timestamp.is_unique and df.timestamp.dt.strftime("%Y-%m-%d").eq(args.session_date).all()
                and (tf == "DAY" or df.timestamp.iloc[0].strftime("%H:%M") == "09:15")
                and df[["open", "high", "low", "close", "volume"]].notna().all().all()
                and (df.high >= df.low).all())

    def chain():
        atm, df = t.get_option_chain("NIFTY", "INDEX", args.expiry, 2)
        return (len(df) == 5 and df["Strike Price"].iloc[2] == atm
                and df[["CE LTP", "PE LTP", "CE OI", "PE OI"]].notna().all().all())

    # Pace individual checks so a throttled symbol is identifiable.
    for symbol in ("ICICIBANK", "NIFTY"):
        time.sleep(2)
        check("quote_" + symbol, lambda: t.get_ltp_data(symbol)[symbol] > 0)
    for tf in ("5", "60", "DAY"):
        check("history_" + tf, lambda: history(tf))
    check("recent_history", lambda: not t.get_historical_data("NIFTY", "INDEX", "60").empty)
    check("option_chain", chain)
    if args.accounts:
        for method in (t.get_funds, t.get_margins, t.get_positions, t.get_holdings, t.get_orderbook):
            expected = (dict, list) if method in (t.get_funds, t.get_margins) else pd.DataFrame
            check(method.__name__, lambda: isinstance(method(), expected))
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
