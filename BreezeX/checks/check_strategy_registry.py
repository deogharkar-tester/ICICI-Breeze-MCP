"""Exercise the local strategy registry without connecting to a broker."""
from breezex import StrategyEngine, ValidationError


def main():
    bot = StrategyEngine(timeframe=5)
    original = bot.create_strategy("NIFTY_EMA", "NIFTY", exchange="INDEX")
    draft = bot.build_strategy("BANK_RSI", "BANKNIFTY", exchange="INDEX", timeframe=15)
    bot.register_strategy(draft)
    print([s.name for s in bot.list_strategies()])
    bot.disable_strategy("NIFTY_EMA")
    updated = bot.update_strategy("NIFTY_EMA", timeframe=10)
    print(bot.get_strategy_status("NIFTY_EMA"))
    if original.config.timeframe != 5 or updated.config.timeframe != 10:
        raise AssertionError("Definition snapshot mismatch")
    try:
        bot.register_strategy(original)
    except ValidationError:
        pass
    else:
        raise AssertionError("Duplicate registration accepted")
    bot.enable_strategy("NIFTY_EMA")
    if bot.unregister_strategy("nifty_ema") != updated or bot.list_strategies() != [draft]:
        raise AssertionError("Unexpected registry contents")
    print("PASS offline strategy registration, updates, enable, disable and removal")


if __name__ == "__main__":
    main()
