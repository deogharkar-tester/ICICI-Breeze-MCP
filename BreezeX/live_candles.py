"""Monitor observed intraday candles. Use Ctrl+C to exit."""
import argparse
from time import sleep

from breezex import BreezeX, BreezeXError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("symbol", nargs="?", default="NIFTY")
    parser.add_argument("--timeframe", default="5")
    parser.add_argument("--seconds", type=int, default=0, help="0 runs until Ctrl+C")
    parser.add_argument("--completed-only", action="store_true")
    args = parser.parse_args()
    if args.seconds < 0:
        parser.error("Use a nonnegative duration.")
    client = BreezeX()
    try:
        client.ws_connect(auto_reconnect=True)
        print("Requested", client.ws_subscribe(args.symbol), flush=True)
        last = None
        elapsed = 0
        while not args.seconds or elapsed < args.seconds:
            if client.get_ws_status()["status"] == "reconnecting":
                sleep(1)
                elapsed += 1
                continue
            try:
                bars = client.get_live_candles(args.symbol, args.timeframe, completed_only=args.completed_only)
            except BreezeXError:
                if client.get_ws_status()["status"] == "reconnecting":
                    continue
                raise
            current = bars.tail(2).to_string(index=False) if not bars.empty else "Waiting for session candles."
            if current != last:
                print(current, flush=True)
                last = current
            sleep(1)
            elapsed += 1
            if client.get_ws_status()["status"] not in ("connected", "reconnecting"):
                raise SystemExit("Socket disconnected.")
    finally:
        client.ws_disconnect()
        print("Quote events received", client.get_tick_stats()["received"])


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Monitor stopped.")
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
