"""Simulate insufficient liquidity and a later complete PAPER basket."""
from unittest.mock import patch

from breezex import OptionStrategyEngine, trading_calendar

if __package__:
    from .check_strategy_fno import market
else:
    from check_strategy_fno import market


def setup(bot, client, prices, **settings):
    plan = OptionStrategyEngine().ratio_spread("NIFTY", strikes=[25000, 25050])
    legs = plan.to_automation_kwargs()
    legs["legs"] = dict(reversed(legs["legs"].items()))
    bot.set_multileg_execution("trend", client, **legs, **settings)
    rows = plan.resolve_legs(client)
    buy, sell = rows["long_call"]["symbol"], rows["short_call"]["symbol"]
    prices.update({buy: 100, sell: 40})
    return buy, sell


def depth(prices, sell, quantity):
    return {symbol: dict(exchange_time=trading_calendar._now(),
                         levels=[dict(bid=value, ask=value, bid_quantity=quantity if symbol == sell else 65,
                                      ask_quantity=quantity if symbol == sell else 65, status="available")])
            for symbol, value in prices.items() if symbol != "NIFTY"}


def main():
    with market() as (bot, client, prices, poll):
        _, sell = setup(bot, client, prices, require_depth=True)
        bot.start()
        with patch.object(client._stream.depth, "cached", side_effect=lambda *_: depth(prices, sell, 65)):
            blocked = poll(0, 25000)["execution"]
        print(blocked)
        if blocked["reason"] != "PARTIAL_LIQUIDITY" or client._stream.ticks.paper.orders:
            raise AssertionError("The incomplete entry should have been blocked")
        with patch.object(client._stream.depth, "cached", side_effect=lambda *_: depth(prices, sell, 130)):
            for minute, spot in ((1, 25000), (2, 24950)):
                event = poll(minute, spot)["execution"]
                print(event["action"], event["status"], event["execution_sequence"])
                if event["status"] != "FILLED":
                    raise AssertionError(event)


if __name__ == "__main__":
    main()
