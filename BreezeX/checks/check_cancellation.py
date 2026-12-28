"""Offline paper cancellation with synthetic prices and a fresh local instrument master."""
from breezex import BreezeX, BreezeXError, ValidationError


def main():
    client = BreezeX(auto_refresh=False, api_key="local", api_secret="local", session_token="local")
    key = client.place_order("RELIANCE", exchange="NSE", transaction_type="BUY",
                             quantity=1, order_type="LIMIT", price=1399, paper_price=1400)
    if not key.startswith("PAPER-") or client.get_paper_order(key)["status"] != "OPEN":
        raise SystemExit("Expected an open paper order.")
    print(key, "OPEN")
    if client.cancel_order(key) != key or client.get_paper_order(key)["status"] != "CANCELLED":
        raise SystemExit("Cancellation check failed.")
    print(key, "CANCELLED")
    try:
        client.cancel_order(key)
    except ValidationError:
        print("PASS duplicate cancellation rejected. Paper only.")
    else:
        raise SystemExit("Duplicate cancellation accepted.")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as error:
        raise SystemExit(str(error)) from None
