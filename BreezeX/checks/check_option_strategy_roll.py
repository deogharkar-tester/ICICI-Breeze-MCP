"""Offline strike change and expiry rollover on synthetic NIFTY option contracts."""
if __package__:
    from .check_option_strategy_calendar_spread import expiries, market
    from .check_option_strategy_premium_protection import bind
else:
    from check_option_strategy_calendar_spread import expiries, market
    from check_option_strategy_premium_protection import bind


def quote_preview(bot, prices, *, next_expiry=False):
    preview = bot.preview_roll("trend", next_expiry=next_expiry)
    for leg in preview["legs"].values():
        prices[leg["contract"]["symbol"]] = 90
    return preview


def main():
    for settings, spot in ((dict(strike_move=50), 25050),
                           (dict(rollover_days=1, rollover_time="10:00"), 25000)):
        with market(download=expiries) as (bot, client, prices, poll):
            bind(bot, client, prices)
            bot.set_auto_roll("trend", **settings)
            bot.start()
            poll(0, 25000)
            prices["NIFTY"] = spot
            preview = quote_preview(bot, prices)
            event = poll(0, spot)
            result = event["execution"]
            print(event["reason"], result["status"], [row["symbol"] for row in result["legs"].values()])
            if result["status"] != "FILLED" or event["reason"] != preview["reason"]:
                raise AssertionError("Expected a complete replacement")
            poll(1, 24950)
            if client._stream.ticks.paper.open_costs:
                raise AssertionError("Expected all contracts closed")


if __name__ == "__main__":
    main()
