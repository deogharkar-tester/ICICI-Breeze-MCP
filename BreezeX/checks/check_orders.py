"""Local previews using the existing instrument cache. No login or order submission."""
from breezex import BreezeX, BreezeXError, ValidationError


def main():
    client = BreezeX(auto_refresh=False, api_key="local", api_secret="local", session_token="local")
    fields = dict(exchange="NSE", transaction_type="BUY", quantity=1, order_type="LIMIT", price=1400)
    print(client.validate_order("RELIANCE", **fields))
    future = client.get_future_script("NIFTY")
    lot = client.get_lot_size(future)
    print(client.validate_order(future, exchange="NFO", transaction_type="SELL",
                                quantity=lot, order_type="SL", price=25000, trigger_price=25001))
    try:
        client.validate_order("RELIANCE", **(fields | {"quantity": 0}))
    except ValidationError:
        print("PASS invalid quantity rejected. No orders sent.")
    else:
        raise SystemExit("FAIL invalid quantity accepted")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as error:
        raise SystemExit(str(error)) from None
