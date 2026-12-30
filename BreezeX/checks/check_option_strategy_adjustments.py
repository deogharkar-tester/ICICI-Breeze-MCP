"""Offline PAPER adjustment, protection exit and fresh-signal re-entry."""
if __package__:
    from .check_option_strategy_roll import bind, expiries, market, quote_preview
else:
    from check_option_strategy_roll import bind, expiries, market, quote_preview


RULES = {
    "UP": {"move": 40, "shifts": {"put": 50}},
    "DOWN": {"move": 30, "shifts": {"call": -50}},
}


def main():
    with market(download=expiries) as (bot, client, prices, poll):
        bind(bot, client, prices)
        bot.set_combined_premium_protection("trend", target=20)
        bot.set_reentry_rules("trend", cooldown_seconds=60, max_trades=3)
        bot.set_adjustment_rules("trend", rules=RULES, reentry_after=["PREMIUM_TARGET"])
        bot.start()
        poll(0, 25000)
        prices["NIFTY"] = 25040
        quote_preview(bot, prices)
        adjustment = poll(0, 25040)
        print(adjustment["reason"], adjustment["execution"]["status"])
        for leg in adjustment["execution"]["legs"].values():
            prices[leg["symbol"]] = 75
        exit_event = poll(0, 25040)
        print(exit_event["reason"], exit_event["execution"]["status"])
        entry = poll(2, 25040)["execution"]
        print("Re-entry", entry["status"])
        if entry["status"] != "FILLED" or entry["action"] != "ENTRY":
            raise AssertionError(entry)
        for leg in entry["legs"].values():
            prices[leg["symbol"]] = 77
        poll(3, 24950)
        if client._stream.ticks.paper.open_costs:
            raise AssertionError("Expected flat PAPER book")


if __name__ == "__main__":
    main()
