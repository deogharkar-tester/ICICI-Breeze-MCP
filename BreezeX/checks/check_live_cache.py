"""Read-only, bounded WebSocket monitor using local cache reads."""
from time import sleep

from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX()
    names = ["NIFTY", "RELIANCE"]
    try:
        client.ws_connect()
        client.ws_subscribe(names)
        client.ws_subscribe("RELIANCE", feed="depth")
        for _ in range(5):
            sleep(1)
            if not client.is_ws_connected():
                raise SystemExit("Socket dropped.")
            prices = client.get_cached_ltp_data(names, max_age_seconds=5)
            book = client.get_cached_depth("RELIANCE", levels=1, max_age_seconds=5)
            print(prices, "Best prices", None if book is None else book[["bid", "ask"]].iloc[0].to_dict())
        print("Quote updates", client.get_tick_stats()["received"],
              "Depth updates", client.get_depth_stats()["received"])
    finally:
        client.ws_disconnect()
    if any(v is not None for v in client.get_cached_ltp_data(names).values()) or client.get_cached_depth("RELIANCE") is not None:
        raise SystemExit("Unexpected data after disconnect.")
    print("Disconnected. Empty cache. None means no recent update.")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
