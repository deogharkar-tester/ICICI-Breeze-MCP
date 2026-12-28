"""Verify local NSE code round trips. Add --live for signed read-only API checks."""
import argparse
import csv
from pathlib import Path
import time

from breezex import BreezeX, BreezeXError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    t = BreezeX()
    info = t.get_instrument_status()
    if not info["available"]:
        raise SystemExit("No validated instrument master available.")
    count = 0
    with Path(info["nse"]["path"]).open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["Series"] == "0":
                continue
            name, code = row["ExchangeCode"].strip().upper(), row["ShortName"].strip().upper()
            if (t.get_stock_code(name, series=row["Series"]) != code
                    or t.get_trading_symbol(code) != name):
                raise SystemExit("NSE mapping mismatch.")
            count += 1
    print("NSE non-index round trips verified", count)
    failed = False
    for name in ("RELIANCE", "HDFCBANK", "INFY", "ICICIBANK", "SBIN"):
        code = t.get_stock_code(name)
        print(name, code, end=" ")
        if not args.live:
            print()
            continue
        try:
            quote = t.get_quote(name)
            ok = quote["stock_code"] == code and float(quote["ltp"]) > 0
            print("PASS" if ok else "FAIL")
            failed |= not ok
        except BreezeXError as exc:
            print(exc.status)
            failed = True
        time.sleep(2)
    if args.live:
        df = t.get_historical_data("RELIANCE", "NSE", "60")
        print("RELIANCE hourly history", "FAIL" if df.empty else "PASS")
        failed |= df.empty
    return int(failed)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
