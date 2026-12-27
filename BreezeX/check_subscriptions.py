"""Read-only socket lifecycle check. Local joins do not prove tick delivery."""
from time import sleep
from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX()
    future = client.get_future_script("NIFTY")
    names = ["NIFTY", "NIFTY 50", "RELIANCE", future]
    try:
        client.ws_connect()
        joined = client.ws_subscribe(names)
        if len(joined) != 3 or client.ws_subscribe(names):
            raise SystemExit("Duplicate join detected.")
        client.ws_subscribe("RELIANCE", feed="depth")
        sleep(2)
        before = client.get_ws_subscriptions()
        print("Locally requested", before)
        if before["quote"] != joined or len(before["depth"]) != 1:
            raise SystemExit("Unexpected subscription state.")
        if len(client.ws_unsubscribe("NIFTY 50")) != 1 or client.ws_unsubscribe("NIFTY"):
            raise SystemExit("Alias removal failed.")
        if client.ws_unsubscribe_all(feed="depth") != 1:
            raise SystemExit("Depth cleanup failed.")
        if client.ws_unsubscribe_all() != 2 or any(client.get_ws_subscriptions().values()):
            raise SystemExit("Quote cleanup failed.")
        sleep(1)
        if not client.is_ws_connected():
            raise SystemExit("Socket dropped.")
        print("PASS local joins, duplicate prevention, alias removal and cleanup")
    finally:
        client.ws_disconnect()


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
