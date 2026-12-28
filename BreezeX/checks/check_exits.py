"""Offline exit checks using synthetic fills and the existing instrument cache."""
from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX(auto_refresh=False, api_key="local", api_secret="local", session_token="local")
    if client.get_trading_mode() != "PAPER":
        raise SystemExit("Expected PAPER mode.")
    client.place_order("RELIANCE", exchange="NSE", transaction_type="BUY", quantity=5,
                       order_type="LIMIT", price=1400, paper_price=1400)
    first = client.exit_position("RELIANCE", quantity=2, price=1405, paper_price=1405)
    if client.get_order_status(first) != "FILLED":
        raise SystemExit("Partial exit failed.")
    future = client.get_future_script("NIFTY")
    lot = client.get_lot_size(future)
    client.place_order(future, exchange="NFO", transaction_type="SELL", quantity=lot,
                       order_type="LIMIT", price=25000, paper_price=25000)
    prices = {"RELIANCE": 1410, future: 24900}
    orders = client.exit_all_positions(prices, paper_prices=prices)
    for name, key in orders.items():
        order = client.get_paper_order(key)["order"]
        print(name, order.transaction_type, order.quantity, client.get_order_status(key))
    if set(orders) != set(prices) or client.exit_all_positions({}):
        raise SystemExit("Expected both paper positions to be closed.")
    print("PASS paper exits only. No broker requests.")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as error:
        raise SystemExit(str(error)) from None
