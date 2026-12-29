"""Replay a PAPER call spread with a combined INR target."""
if __package__:
    from .check_strategy_fno import market
else:
    from check_strategy_fno import market


def main():
    with market() as (bot, client, prices, poll):
        bot.set_multileg_execution("trend", client, legs={
            "lower": dict(instrument="CE", strike="ATM", direction="LONG"),
            "upper": dict(instrument="CE", strike="OTM", direction="SHORT"),
        })
        bot.set_auto_protection("trend", stoploss=500, target=300)
        legs = bot.preview_multileg_contracts("trend", spot_price=25000)
        lower, upper = (p["contract"]["symbol"] for p in legs.values())
        prices.update({lower: 100, upper: 70})
        bot.start()
        entry = poll(0, 25000)["execution"]
        print(entry)
        prices.update({lower: 110, upper: 75})
        event = poll(0, 25050)
        print(event)
        if entry["status"] != "FILLED" or event["execution"]["gross_pnl"] != 325:
            raise AssertionError("Unexpected spread result")


if __name__ == "__main__":
    main()
