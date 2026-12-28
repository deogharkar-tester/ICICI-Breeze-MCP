"""Offline DAY stop-limit lifecycle with a fresh master and synthetic prices."""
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

    fields = dict(exchange="NSE", quantity=2, transaction_type="SELL", trigger_price=1390, price=1389)
    key = client.place_stoploss_order("RELIANCE", **fields, paper_price=1400)
    check(key, "TRIGGER_PENDING")
    client.modify_order(key, trigger_price=1392, price=1391, paper_price=1400)
    check(key, "TRIGGER_PENDING")
    client.cancel_order(key)
    check(key, "CANCELLED")
    gap = client.place_stoploss_order("RELIANCE", **fields, paper_price=1387, idempotency_key="gap")
    check(gap, "OPEN")
    if not client.get_paper_order(gap)["triggered"] or client.get_execution_price(gap) is not None:
        raise SystemExit("Expected a triggered but unfilled stop.")
    client.cancel_order(gap)
    filled = client.place_stoploss_order("RELIANCE", **fields, paper_price=1390, idempotency_key="fill")
    check(filled, "FILLED")
    if client.get_execution_price(filled) != 1390:
        raise SystemExit("Unexpected execution price.")
    print("PASS paper stops only. No broker requests.")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as error:
        raise SystemExit(str(error)) from None
