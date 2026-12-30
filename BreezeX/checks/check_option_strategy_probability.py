"""Compare complementary expiry probabilities using synthetic option prices."""
from math import isclose

from breezex import OptionStrategyEngine

if __package__:
    from .check_strategy_fno import market
else:
    from check_strategy_fno import market


def main():
    engine = OptionStrategyEngine(risk_free_rate=.06)
    with market() as (_, client, _, _):
        probabilities = []
        for direction in ("LONG", "SHORT"):
            plan = engine.straddle("NIFTY", direction=direction, strike=25000)
            rows = plan.resolve_legs(client)
            prices = {row["symbol"]: 100 for row in rows.values()}
            report = plan.get_probability_of_profit(client, spot_price=25000, premiums=prices, iv=.20)
            print(plan.name, f'{report["pop_percent"]:.2f}%', report["profit_ranges"])
            probabilities.append(report["probability_of_profit"])
        if not isclose(sum(probabilities), 1):
            raise AssertionError("Expected complementary probabilities before costs")


if __name__ == "__main__":
    main()
