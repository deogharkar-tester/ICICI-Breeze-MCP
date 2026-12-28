"""Stream Breeze quotes without REST polling. Ctrl+C stops the monitor."""
import argparse
from time import sleep

from breezex import BreezeX, BreezeXError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("symbols", nargs="*", default=["NIFTY", "RELIANCE"])
    parser.add_argument("--seconds", type=int, default=0, help="Stop after N seconds, default until Ctrl+C")
    args = parser.parse_args()
    if args.seconds < 0:
        parser.error("Use a nonnegative duration.")
    client = BreezeX()

    def display(tick):
        print(tick["received_at"].isoformat(timespec="milliseconds"), tick["trading_symbol"],
              tick["ltp"], "last trade", tick["last_trade_time"], flush=True)

    client.set_tick_callback(display)
    try:
        client.ws_connect(auto_reconnect=True)
        print("Requested", client.ws_subscribe(args.symbols), flush=True)
        elapsed = 0
        while not args.seconds or elapsed < args.seconds:
            sleep(1)
            elapsed += 1
            if client.get_ws_status()["status"] not in ("connected", "reconnecting"):
                raise SystemExit("Socket disconnected.")
    finally:
        client.ws_disconnect()
        stats = client.get_tick_stats()
        print(stats)
        if not stats["received"]:
            print("No valid quote ticks observed. Delivery is unverified.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Monitor stopped.")
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
