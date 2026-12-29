"""Verify offline automation configuration without any credentials."""
from breezex import StrategyEngine, ValidationError


def main():
    bot = StrategyEngine(mode="PAPER", timeframe=5, warmup_bars=30)
    original = bot.get_strategy_config()
    bot.configure_strategy(max_age_seconds=15)
    draft = bot.build_strategy("NIFTY_EMA", "NIFTY", exchange="INDEX", timeframe=15)
    print(draft)
    if draft.config.timeframe != 15 or bot.get_strategy_config()["timeframe"] != 5:
        raise AssertionError("Definition overrides changed engine settings")
    try:
        bot.configure_strategy(mode="LIVE", timeframe=10)
    except ValidationError:
        pass
    else:
        raise AssertionError("Unexpected live mode activation")
    if bot.get_strategy_config()["timeframe"] != 5 or bot.reset_strategy_config() != original:
        raise AssertionError("Configuration rollback or reset failed")
    if draft.config.max_age_seconds != 15:
        raise AssertionError("Reset changed an existing definition")
    print("PASS offline strategy configuration, isolation and PAPER mode")


if __name__ == "__main__":
    main()
