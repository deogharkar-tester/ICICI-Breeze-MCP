"""Check the six primary index aliases locally, optionally verifying live data."""
import argparse
import csv
from pathlib import Path
import time

from breezex import BreezeX, BreezeXError

PRIMARY = ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "INDIAVIX")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Request quotes and daily history")
    args = parser.parse_args()
    client = BreezeX()
    snapshot = client.get_instrument_status()
    if not snapshot["available"]:
        raise SystemExit("No available instrument snapshot.")
    count = 0
    with Path(snapshot["nse"]["path"]).open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["Series"] != "0":
                continue
            name, code = row["Token"].strip().upper(), row["ShortName"].strip().upper()
            if client.get_stock_code("INDEX:" + name) != code or client.get_trading_symbol(code) != name:
                raise SystemExit("Index round-trip mismatch.")
            count += 1
    print("Local index records verified", count)
    failed = False
    for name in PRIMARY:
        code = client.get_stock_code(name)
        print(name, code, client.get_trading_symbol(code), flush=True)
        if not args.live:
            continue
        for label in ("quote", "history"):
            try:
                if label == "quote":
                    row = client.get_quote(name)
                    ok = row["stock_code"] == code and float(row["ltp"]) > 0
                else:
                    bars = client.get_historical_data(name, "INDEX", "DAY")
                    ok = not bars.empty and bars.close.iloc[-1] > 0
                result = "PASS" if ok else "unexpected_result"
            except BreezeXError as exc:
                result = exc.status
            print(" ", label, result, flush=True)
            failed |= result != "PASS"
            time.sleep(2)
    return int(failed)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
