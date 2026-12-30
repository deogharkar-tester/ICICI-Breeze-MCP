"""Offline short iron butterfly using a synthetic NIFTY option ladder."""
from breezex import OptionStrategyEngine

if __package__:
    from .check_option_strategy_iron_condor import market, wings
else:
    from check_option_strategy_iron_condor import market, wings


def main():
    with market(download=wings) as (_, client, _, _):
        plan = OptionStrategyEngine(expiry="CURRENT_WEEK").iron_butterfly("NIFTY", hedge_distance=100)
        fixed = plan.pin_contracts(client, spot_price=25000)
        legs = fixed.resolve_legs(client)
        quotes = {"long_put": 30, "short_put": 65, "short_call": 70, "long_call": 35}
        prices = {row["symbol"]: quotes[name] for name, row in legs.items()}
        for name, row in legs.items():
            print(name, row["symbol"], row["units"])
        report = fixed.get_expiry_payoff(client, premiums=prices)
        for key in ("max_profit", "max_loss", "breakevens"):
            print(key, report[key])
        if (report["max_profit"], report["max_loss"], report["breakevens"]) != (4550, 1950, [24930, 25070]):
            raise AssertionError("Unexpected iron butterfly payoff")
        print("PASS offline iron butterfly")


if __name__ == "__main__":
    main()
