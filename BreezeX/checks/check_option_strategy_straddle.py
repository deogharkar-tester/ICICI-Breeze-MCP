"""Compare synthetic long and short straddles without broker access."""
from breezex import OptionStrategyEngine

if __package__:
    from .check_strategy_fno import market
else:
    from check_strategy_fno import market


def main():
    with market() as (_, client, _, _):
        engine = OptionStrategyEngine(expiry="CURRENT_WEEK")
        for direction in ("LONG", "SHORT"):
            draft = engine.straddle("NIFTY", direction=direction)
            plan = draft.pin_contracts(client, spot_price=25000)
            legs = plan.resolve_legs(client)
            prices = {legs["call"]["symbol"]: 100, legs["put"]["symbol"]: 80}
            report = plan.get_expiry_payoff(client, premiums=prices)
            print(direction, report["max_profit"], report["max_loss"], report["breakevens"])
            bounded, unlimited = (("max_loss", "max_profit") if direction == "LONG"
                                  else ("max_profit", "max_loss"))
            if (report[bounded] != 11700 or not report[unlimited].is_infinite()
                    or report["breakevens"] != [24820, 25180]):
                raise AssertionError("Unexpected payoff")
        print("PASS offline straddle comparison")


if __name__ == "__main__":
    main()
