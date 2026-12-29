"""Offline strategy protection with synthetic quotes and a real PAPER book."""
if __package__:
    from .check_strategy_execution import simulation
else:
    from check_strategy_execution import simulation


def main():
    with simulation() as (engine, client, step):
        engine.set_auto_protection("trend", stoploss=5, target=15, trail_amount=4, step=2)
        engine.start()
        for minute, price in enumerate([101, 107, 110, 105]):
            event = step(minute, price)
            levels = engine.get_auto_protection("trend")
            print(price, levels["stop_price"], event["reason"], event["execution"]["status"])
        if event["reason"] != "TRAILING_STOPLOSS" or client.get_net_quantity("RELIANCE", mode="PAPER"):
            raise AssertionError(event)


if __name__ == "__main__":
    main()
