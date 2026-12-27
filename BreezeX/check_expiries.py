"""Inspect the current NFO master. Add --live to check indexed Breeze reads."""
import argparse
import time

from breezex import BreezeX, BreezeXError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    t = BreezeX()
    print("Master status", t.get_instrument_status()["status"])
    for name in ("NIFTY", "BANKNIFTY", "RELIANCE"):
        print(name, "options", t.get_expiry_date(Underlying=name, opt_fut="OPTION"))
        print(name, "futures", t.get_expiry_date(name, "FUTURE"))
        print(name, "monthly", t.get_monthly_expiry(name), "nearest option DTE", t.get_days_to_expiry(name))
    print("NIFTY weekly", t.get_weekly_expiry("NIFTY"))
    if not args.live:
        return 0
    atm, frame = t.get_option_chain(Underlying="NIFTY", exchange="INDEX", expiry=1, num_strikes=2)
    if frame.empty or atm not in frame["Strike Price"].values:
        raise SystemExit("Option chain check failed.")
    print("PASS NIFTY option chain, slot 1")
    time.sleep(2)
    if not t.get_quote("NIFTY", expiry=1, side="CE", strike=atm).get("ltp"):
        raise SystemExit("Option quote check failed.")
    print("PASS NIFTY call quote, slot 1")
    time.sleep(2)
    if not t.get_quote("NIFTY", expiry=1).get("ltp"):
        raise SystemExit("Future quote check failed.")
    print("PASS NIFTY future quote, slot 1")
    time.sleep(2)
    if t.get_historical_data("NIFTY", "NFO", "60", expiry=0).empty:
        raise SystemExit("Futures history check failed.")
    print("PASS NIFTY futures history, slot 0")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BreezeXError as error:
        raise SystemExit(error.status) from None
