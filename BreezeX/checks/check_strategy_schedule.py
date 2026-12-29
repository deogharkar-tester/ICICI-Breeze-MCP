"""Demonstrate scheduled callbacks at fixed IST timestamps, entirely offline."""
from breezex import StrategyEngine


def main():
    bot = StrategyEngine()
    bot.create_strategy("Trend", "NIFTY", exchange="INDEX")
    bot.create_strategy("Review", "BANKNIFTY", exchange="INDEX")
    bot.schedule_strategy("Trend", interval_minutes=5, start_time="09:30", end_time="10:00")
    bot.schedule_strategy("Review", times=["09:35", "14:30"])
    bot.start()
    for stamp, expected in [
        ("2026-01-26T09:30", []),
        ("2026-01-27T09:30", ["Trend"]),
        ("2026-01-27T09:30:45", []),
        ("2026-01-27T09:35", ["Trend", "Review"]),
        ("2026-01-27T10:00", []),
        ("2026-01-27T14:30", ["Review"]),
    ]:
        results = bot.run_pending(lambda strategy: strategy.symbol, at=stamp)
        print(stamp, results)
        if list(results) != expected:
            raise AssertionError("Unexpected scheduled dispatch")
    bot.stop()
    print("PASS fixed times, intervals, holidays and duplicate prevention")


if __name__ == "__main__":
    main()
