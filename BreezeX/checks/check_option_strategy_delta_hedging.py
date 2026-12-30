"""Synthetic spot and futures ticks for a two-lot PAPER straddle."""
if __package__:
    from .check_option_strategy_premium_protection import bind, market
else:
    from check_option_strategy_premium_protection import bind, market


def main():
    with market() as (bot, client, prices, poll):
        bind(bot, client, prices, direction="LONG", lots=2)
        config = bot.set_delta_hedging("trend", risk_free_rate=.06, iv=.20, max_lots=2, delta_band=10)
        future = config["contract"]["symbol"]
        bot.start()
        for spot, expected in ((25000, 0), (25300, -1), (25700, -2), (25000, 0)):
            prices[future] = spot + 20
            event = poll(0, spot)
            state = bot.get_delta_hedging("trend")
            print(spot, event["execution"]["action"], round(state["option_delta"], 2),
                  state["lots"], round(state["net_delta"], 2))
            if state["lots"] != expected:
                raise AssertionError("Unexpected hedge size")
        if poll(1, 24950)["execution"]["status"] != "FILLED" or client._stream.ticks.paper.open_costs:
            raise AssertionError("Expected a flat paper book")


if __name__ == "__main__":
    main()
