"""Offline tracking example using synthetic prices and a fresh local instrument cache."""
from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX(auto_refresh=False, api_key="local", api_secret="local", session_token="local")
    key = client.place_order("RELIANCE", exchange="NSE", transaction_type="BUY",
                             quantity=2, order_type="LIMIT", price=1399, paper_price=1400)
    print("Initial", client.get_order_status(key))
    if client.wait_for_order(key, timeout=0) is not None:
        raise SystemExit("Expected an open paper order.")
    client.modify_order(key, price=1400, paper_price=1400)
    result = client.wait_for_order(key, timeout=1)
    if not result or result["status"] != "FILLED" or result["filled_quantity"] != 2:
        raise SystemExit("Unexpected simulated execution.")
    print("Final", result["status"], "Filled units", result["filled_quantity"])
    print("PASS paper tracking only.")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as error:
        raise SystemExit(str(error)) from None
