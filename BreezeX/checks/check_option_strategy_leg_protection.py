"""Close each short straddle leg on its own PAPER premium threshold."""
if __package__:
    from .check_option_strategy_premium_protection import bind, market
else:
    from check_option_strategy_premium_protection import bind, market


def main():
    with market() as (bot, client, prices, poll):
        call, put = bind(bot, client, prices)
        bot.set_leg_protection("trend", "call", stoploss=10, exit_scope="LEG")
        bot.set_leg_protection("trend", "put", target=25, unit="PERCENT", exit_scope="LEG")
        bot.start()
        poll(0, 25000)
        for symbol, price, expected in ((call, 110, "LEG_STOPLOSS"), (put, 60, "LEG_TARGET")):
            prices[symbol] = price
            event = poll(0, 25000)
            report = event["execution"]
            print(event["triggered_legs"], report["status"], report["gross_pnl"])
            if report["status"] != "FILLED" or event["reason"] != expected or len(report["legs"]) != 1:
                raise AssertionError("Unexpected leg exit")
        if client._stream.ticks.paper.open_costs:
            raise AssertionError("Expected a flat basket")


if __name__ == "__main__":
    main()
