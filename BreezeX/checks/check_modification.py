"""Offline order modification with a fresh instrument cache and synthetic prices."""
from breezex import BreezeX, BreezeXError, ValidationError


def main():
    client = BreezeX(auto_refresh=False, api_key="local", api_secret="local", session_token="local")
    key = client.place_order("RELIANCE", exchange="NSE", transaction_type="BUY",
                             quantity=1, order_type="LIMIT", price=1399, paper_price=1400)
    if not key.startswith("PAPER-") or client.get_paper_order(key)["status"] != "OPEN":
        raise SystemExit("Expected an open paper order.")
    print(key, "OPEN")
    changed = client.modify_order(key, quantity=2, price=1400, paper_price=1400)
    result = client.get_paper_order(key)
    if (changed != key or result["order"].quantity != 2 or result["status"] != "FILLED"
            or result["fill_price"] != 1400):
        raise SystemExit("Modification check failed.")
    print(key, "FILLED", result["order"].quantity, "units at", result["fill_price"])
    try:
        client.modify_order(key, price=1401)
    except ValidationError:
        print("PASS filled order cannot be edited. Paper only.")
    else:
        raise SystemExit("Unexpected amendment to a filled order.")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as error:
        raise SystemExit(str(error)) from None
