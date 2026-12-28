"""Check listed NFO symbols. Use --live for public market data via Breeze."""
import argparse
import time

from breezex import BreezeX, BreezeXError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--underlying", default="NIFTY")
    parser.add_argument("--strike", required=True, help="Listed strike for both CE and PE")
    parser.add_argument("--expiry", default="0", help="Index or YYYY-MM-DD for options")
    parser.add_argument("--future-expiry", default="0", help="Index or YYYY-MM-DD for futures")
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    t = BreezeX()

    def expiry(v):
        return int(v) if v.isdecimal() else v

    symbols = [t.get_future_script(args.underlying, expiry(args.future_expiry))]
    for side in ("CE", "PE"):
        symbols.append(t.get_option_symbol(args.underlying, expiry(args.expiry), args.strike, side))
    failed = False
    for symbol in symbols:
        print(symbol, flush=True)
        if not args.live:
            continue
        for check in ("ltp", "hourly_history"):
            try:
                if check == "ltp":
                    ok = t.get_ltp_data([symbol])[symbol] > 0
                else:
                    bars = t.get_historical_data(symbol, "NFO", "60")
                    ok = not bars.empty and bars.close.notna().all()
                status = "PASS" if ok else "no usable price or candles"
            except BreezeXError as exc:
                status = exc.status
            print(check, status, flush=True)
            failed |= status != "PASS"
            time.sleep(2)
    return int(failed)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
