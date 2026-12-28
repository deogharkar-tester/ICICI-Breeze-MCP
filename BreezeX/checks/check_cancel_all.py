"""Offline batch cancellation with a fresh local instrument master."""
from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX(auto_refresh=False, api_key="local", api_secret="local", session_token="local")
    if client.get_trading_mode() != "PAPER":
        raise SystemExit("Expected PAPER mode.")
    fields = dict(exchange="NSE", quantity=1, paper_price=1400)
    entry = client.place_order("RELIANCE", transaction_type="BUY", order_type="LIMIT", price=1400, **fields)
    stop = client.place_stoploss_order("RELIANCE", transaction_type="SELL", trigger_price=1390, price=1389, **fields)
    target = client.place_target_order("RELIANCE", transaction_type="SELL", target_price=1410, **fields)
    cancelled = client.cancel_all_orders(exchange="NSE")
    if set(cancelled) != {stop, target} or client.cancel_all_orders():
        raise SystemExit("Unexpected cancellation list.")
    for label, key, expected in (("Entry", entry, "FILLED"), ("Stop", stop, "CANCELLED"),
                                 ("Target", target, "CANCELLED")):
        status = client.get_order_status(key)
        print(label, status)
        if status != expected:
            raise SystemExit("Unexpected order status.")
    print("PASS paper only. The simulated position remains open.")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as error:
        raise SystemExit(str(error)) from None
