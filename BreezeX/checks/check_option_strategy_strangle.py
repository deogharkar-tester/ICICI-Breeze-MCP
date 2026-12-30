"""Compare synthetic strangles with one call and one put, without broker access."""
from breezex import OptionStrategyEngine

if __package__:
    from .check_strategy_fno import market
else:
    from check_strategy_fno import market


def main():
    with market() as (_, client, _, _):
        engine = OptionStrategyEngine(expiry="CURRENT_WEEK")
        for direction in ("LONG", "SHORT"):
            plan = engine.strangle("NIFTY", direction=direction).pin_contracts(client, spot_price=25000)
            legs = plan.resolve_legs(client)
            prices = {legs["call"]["symbol"]: 70, legs["put"]["symbol"]: 60}
            report = plan.get_expiry_payoff(client, premiums=prices)
            print(direction, report["max_profit"], report["max_loss"], report["breakevens"])
            bounded, unlimited = (("max_loss", "max_profit") if direction == "LONG"
                                  else ("max_profit", "max_loss"))
            if (report[bounded] != 8450 or not report[unlimited].is_infinite()
                    or report["breakevens"] != [24820, 25180]):
                raise AssertionError("Unexpected strangle payoff")
        print("PASS offline strangle comparison")


if __name__ == "__main__":
    main()
