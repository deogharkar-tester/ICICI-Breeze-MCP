"""Offline paper fills using synthetic prices and a fresh local master."""
from decimal import Decimal

from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX(auto_refresh=False, api_key="local", api_secret="local", session_token="local")
    request = dict(exchange="NSE", transaction_type="BUY", quantity=2, order_type="LIMIT", price=1400)
    key = client.place_order("RELIANCE", **request, paper_price="1399.90")
    pending = client.place_order("RELIANCE", **request, paper_price=1401, idempotency_key="pending")
    book = client.get_tradebook()
    print(book[["stock_code", "action", "quantity", "execution_price", "trading_mode"]])
    if (client.get_execution_price(key) != Decimal("1399.90") or
            client.get_execution_price(pending) is not None or book.order_id.tolist() != [key]):
        raise SystemExit("Unexpected paper trade records.")
    print("PASS one fill and one open order. No broker requests.")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as error:
        raise SystemExit(str(error)) from None
