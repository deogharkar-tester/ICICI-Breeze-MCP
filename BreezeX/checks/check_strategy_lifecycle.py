"""Exercise manual lifecycle control without credentials, market data or orders."""
from breezex import StrategyEngine


def main():
    bot = StrategyEngine()
    bot.create_strategy("NIFTY_EMA", "NIFTY", exchange="INDEX")
    bot.create_strategy("BANK_RSI", "BANKNIFTY", exchange="INDEX")
    bot.start()
    bot.pause("BANK_RSI")
    active = bot.run_once(lambda draft: draft.symbol)
    if active != {"NIFTY_EMA": "NIFTY"}:
        raise AssertionError("Paused strategy received work")
    bot.resume("BANK_RSI")
    print(bot.run_once(lambda draft: draft.symbol))
    stopped = bot.stop()
    if len(stopped) != 2 or bot.run_once(lambda draft: draft.symbol):
        raise AssertionError("Unexpected stopped state")
    print("PASS start, pause, resume, manual cycles and stop")


if __name__ == "__main__":
    main()
