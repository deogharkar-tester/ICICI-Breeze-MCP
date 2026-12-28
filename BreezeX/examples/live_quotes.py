"""Read-only BreezeX quote monitor. Run with --once for a snapshot."""
import argparse
from time import sleep

from breezex import AuthenticationError, BreezeX, BreezeXError, NetworkError, RateLimitError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("symbol", nargs="?", default="NIFTY")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    client = BreezeX()
    failures = 0
    while True:
        try:
            quote = client.get_advanced_quote(args.symbol, max_age_seconds=30)
        except NetworkError:
            failures += 1
            if args.once or failures >= 3:
                raise
            print("Network unavailable. Retrying in 30 seconds.", flush=True)
            sleep(30)
            continue
        failures = 0
        status = quote["freshness"]
        print(f"{quote['checked_at']:%H:%M:%S} IST | {args.symbol} | "
              f"LTP {quote['ltp']:.2f} | {status} | last trade {quote['last_trade_time']}",
              flush=True)
        if args.once or quote["market_open"] is not True:
            return
        if not quote["is_fresh"]:
            print("Skipping this update because trade freshness is unverified.", flush=True)
        sleep(10)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Monitor stopped.")
    except AuthenticationError:
        raise SystemExit("Check your Breeze login. Renew expired tokens with python -m breezex.renew.")
    except RateLimitError:
        raise SystemExit("Request limit reached. Pause before restarting.")
    except BreezeXError as error:
        raise SystemExit(error.status) from None
