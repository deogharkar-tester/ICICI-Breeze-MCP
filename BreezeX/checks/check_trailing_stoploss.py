"""Offline trailing checks with a fresh local instrument master and synthetic prices."""
from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX(auto_refresh=False, api_key="local", api_secret="local", session_token="local")
    if client.get_trading_mode() != "PAPER":
        raise SystemExit("Expected PAPER mode.")
    for side, sign in (("SELL", 1), ("BUY", -1)):
        initial = 1400 - sign * 10
        key = client.place_stoploss_order("RELIANCE", exchange="NSE", transaction_type=side,
                                          quantity=1, trigger_price=initial, price=initial-sign,
                                          paper_price=1400)
        for move, expected in [(0, 0), (1, 0), (5, 5), (3, 5), (8, 8)]:
            reference = 1400 + sign * move
            changed = client.trailing_stoploss(key, trail_amount=10, step=2, paper_price=reference)
            order = client.get_paper_order(key)["order"]
            print(side, "LTP", reference, "trigger", order.trigger_price, "limit", order.price,
                  "updated" if changed else "unchanged")
            trigger = initial + sign * expected
            if (order.trigger_price, order.price) != (trigger, trigger-sign):
                raise SystemExit("Unexpected trailing prices.")
        client.cancel_order(key)
    print("PASS both directions. Paper only. No broker requests.")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as error:
        raise SystemExit(str(error)) from None
