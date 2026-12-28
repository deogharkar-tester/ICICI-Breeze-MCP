"""Offline target orders using a fresh local instrument cache and synthetic prices."""
from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX(auto_refresh=False, api_key="local", api_secret="local", session_token="local")
    if client.get_trading_mode() != "PAPER":
        raise SystemExit("Expected PAPER mode.")

    def check(key, expected):
        status = client.get_order_status(key)
        print(key, status)
        if status != expected:
            raise SystemExit(f"Expected {expected}.")

    fields = dict(exchange="NSE", quantity=2, paper_price=1400)
    sell = client.place_target_order("RELIANCE", transaction_type="SELL", target_price=1410, **fields)
    check(sell, "OPEN")
    client.modify_order(sell, price=1405, paper_price=1406)
    check(sell, "FILLED")
    if client.get_execution_price(sell) != 1406:
        raise SystemExit("Unexpected execution price.")
    buy = client.place_target_order("RELIANCE", transaction_type="BUY", target_price=1390, **fields)
    check(buy, "OPEN")
    client.cancel_order(buy)
    check(buy, "CANCELLED")
    print("PASS paper targets only. No broker requests.")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as error:
        raise SystemExit(str(error)) from None
