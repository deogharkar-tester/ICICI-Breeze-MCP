"""Offline paper placement with a fresh local master and a synthetic price."""
from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX(auto_refresh=False, api_key="local", api_secret="local", session_token="local")
    if client.get_trading_mode() != "PAPER":
        raise SystemExit("Expected PAPER mode.")
    for reference, expected in [(1399, "FILLED"), (1401, "CANCELLED")]:
        key = client.place_order("RELIANCE", exchange="NSE", transaction_type="BUY",
                                 quantity=1, order_type="LIMIT", price=1400,
                                 validity="IOC", paper_price=reference, idempotency_key=expected)
        record = client.get_paper_order(key)
        print(key, record["status"], record["fill_price"])
        if not key.startswith("PAPER-") or record["status"] != expected:
            raise SystemExit("Unexpected paper outcome.")
    print("PASS simulated orders only.")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as error:
        raise SystemExit(str(error)) from None
