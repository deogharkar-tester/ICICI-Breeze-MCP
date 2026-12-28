"""Offline paper order callbacks with a fresh instrument cache and synthetic prices."""
from queue import Empty, Queue

from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX(auto_refresh=False, api_key="local", api_secret="local", session_token="local")
    events = Queue()
    client.subscribe_order_updates(events.put, mode="PAPER")
    try:
        key = client.place_order("RELIANCE", exchange="NSE", transaction_type="BUY",
                                 quantity=2, order_type="LIMIT", price=1399, paper_price=1400)
        client.modify_order(key, quantity=3, paper_price=1400)
        client.cancel_order(key)
        fill = client.place_order("RELIANCE", exchange="NSE", transaction_type="BUY",
                                  quantity=1, order_type="LIMIT", price=1400, paper_price=1400)
        for expected in [(key, "PLACED", "OPEN"), (key, "MODIFIED", "OPEN"),
                         (key, "CANCELLED", "CANCELLED"), (fill, "PLACED", "FILLED")]:
            update = events.get(timeout=2)
            print(update["event"], update["status"], update["quantity"])
            if (update["order_id"], update["event"], update["status"]) != expected:
                raise SystemExit("Unexpected update.")
    except Empty:
        raise SystemExit("Missing order update.") from None
    finally:
        client.unsubscribe_order_updates()
    print("PASS four paper updates. No broker requests.")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as error:
        raise SystemExit(str(error)) from None
