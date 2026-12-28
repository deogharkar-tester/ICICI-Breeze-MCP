"""Print streaming depth for one or more listed instruments. Ctrl+C stops."""
import argparse
from time import sleep

from breezex import BreezeX, BreezeXError


def display(snapshot):
    print(snapshot["trading_symbol"], snapshot["exchange_time"] or snapshot["received_at"],
          "\nLevel | Bid orders | Bid qty | Bid | Ask | Ask qty | Ask orders | Spread")
    for row in snapshot["levels"]:
        fields = ("level", "bid_orders", "bid_quantity", "bid", "ask", "ask_quantity", "ask_orders", "spread")
        print(" | ".join(str(row[key]) if row[key] is not None else "-" for key in fields), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("symbols", nargs="*", default=["RELIANCE"])
    parser.add_argument("--seconds", type=int, default=0, help="0 runs until Ctrl+C")
    args = parser.parse_args()
    if args.seconds < 0:
        parser.error("Use a nonnegative duration.")
    client = BreezeX()
    client.set_depth_callback(display)
    try:
        client.ws_connect(auto_reconnect=True)
        print("Requested depth", client.ws_subscribe(args.symbols, feed="depth"), flush=True)
        elapsed = 0
        while not args.seconds or elapsed < args.seconds:
            sleep(1)
            elapsed += 1
            if client.get_ws_status()["status"] not in ("connected", "reconnecting"):
                raise SystemExit("Market socket disconnected.")
    finally:
        client.ws_disconnect()
        stats = client.get_depth_stats()
        print(stats)
        if not stats["received"]:
            print("No valid depth updates observed. Delivery is unverified.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Monitor stopped.")
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
