"""Offline duplicate checks using synthetic prices and a fresh local master."""
from concurrent.futures import ThreadPoolExecutor

from breezex import BreezeX, BreezeXError, DuplicateOrderError


def main():
    client = BreezeX(auto_refresh=False, api_key="local", api_secret="local", session_token="local")
    if client.get_trading_mode() != "PAPER":
        raise SystemExit("Expected PAPER mode.")
    order = dict(tradingsymbol="RELIANCE", exchange="NSE", quantity=1, transaction_type="BUY",
                 order_type="LIMIT", price=1400, paper_price=1400)

    def submit(_):
        return client.place_order(**order, idempotency_key="demo-signal-1")

    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = set(pool.map(submit, range(12)))
    if len(ids) != 1 or len(client.get_tradebook()) != 1:
        raise SystemExit("Unexpected duplicate paper fills.")
    try:
        client.place_order(**order)
    except DuplicateOrderError as error:
        if error.order_id not in ids:
            raise SystemExit("Unexpected duplicate reference.")
    else:
        raise SystemExit("Unkeyed repeat was not blocked.")
    print("PASS 12 keyed calls, one paper fill, unkeyed repeat blocked. No broker requests.")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as error:
        raise SystemExit(str(error)) from None
