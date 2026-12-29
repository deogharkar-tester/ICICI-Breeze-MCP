"""Offline strategy dispatch at fixed IST times using the bundled calendar."""
from breezex import StrategyEngine


def main():
    bot = StrategyEngine()
    bot.create_strategy("Cash", "ICICIBANK", exchange="NSE")
    bot.create_strategy("Index", "NIFTY", exchange="INDEX")
    bot.start()
    for stamp, expected in [
        ("2026-01-26T10:00", "NON_TRADING_DAY"),
        ("2026-01-27T09:14", "BEFORE_OPEN"),
        ("2026-01-27T09:15", "OPEN"),
        ("2026-01-27T15:30", "AFTER_CLOSE"),
    ]:
        status = bot.get_market_status("Cash", at=stamp)
        dispatched = bot.run_market_cycle(lambda draft: draft.symbol, at=stamp)
        print(stamp, status["market_state"], dispatched)
        if status["market_state"] != expected or len(dispatched) != (2 if expected == "OPEN" else 0):
            raise AssertionError("Unexpected market eligibility")
    print("PASS scheduled market hours and trading-day filtering")


if __name__ == "__main__":
    main()
