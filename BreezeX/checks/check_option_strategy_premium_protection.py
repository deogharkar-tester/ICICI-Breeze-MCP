"""Replay long and short straddle premium exits without a broker connection."""
from breezex import OptionStrategyEngine

if __package__:
    from .check_strategy_fno import market
else:
    from check_strategy_fno import market


def bind(bot, client, prices, direction="SHORT", lots=1, require_depth=False):
    plan = OptionStrategyEngine().straddle("NIFTY", direction=direction, strike=25000, lots=lots)
    bot.set_multileg_execution("trend", client, require_depth=require_depth, **plan.to_automation_kwargs())
    rows = plan.resolve_legs(client)
    call, put = rows["call"]["symbol"], rows["put"]["symbol"]
    prices.update({call: 100, put: 80})
    return call, put


def main():
    for direction, reason in (("SHORT", "PREMIUM_TARGET"), ("LONG", "PREMIUM_STOPLOSS")):
        with market() as (bot, client, prices, poll):
            call, put = bind(bot, client, prices, direction)
            bot.set_combined_premium_protection("trend", stoploss=20, target=30)
            bot.start()
            poll(0, 25000)
            state = bot.get_combined_premium_protection("trend")
            print(direction, "entry", state["entry_premium"], "stop", state["stop_premium"],
                  "target", state["target_premium"])
            prices.update({call: 80, put: 70})
            event = poll(0, 25000)
            print(event["reason"], event["execution"]["status"], event["gross_pnl"])
            if event["reason"] != reason or client._stream.ticks.paper.open_costs:
                raise AssertionError("Expected a complete premium exit")


if __name__ == "__main__":
    main()
