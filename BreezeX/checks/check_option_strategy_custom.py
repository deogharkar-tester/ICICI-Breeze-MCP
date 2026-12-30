"""Six-leg call and put butterflies on synthetic contracts."""
from breezex import OptionStrategyEngine

if __package__:
    from .check_strategy_fno import market
else:
    from check_strategy_fno import market


def butterflies():
    return OptionStrategyEngine().custom_strategy("NIFTY", name="Two butterflies", legs=[
        dict(name=f"{side}_{strike}", instrument=side, direction=direction, strike=strike, lots=lots)
        for side in ("CE", "PE")
        for strike, direction, lots in ((24950, "LONG", 1), (25000, "SHORT", 2), (25050, "LONG", 1))
    ])


def main():
    with market() as (_, client, _, _):
        plan = butterflies()
        rows = plan.resolve_legs(client)
        prices = {r["symbol"]: price for r, price in zip(rows.values(), (110, 70, 40, 40, 70, 110), strict=True)}
        report = plan.get_expiry_payoff(client, premiums=prices)
        print(plan.name, "legs", len(rows), "max profit", report["max_profit"],
              "max loss", report["max_loss"], "breakevens", report["breakevens"])
        if (report["max_profit"], report["max_loss"], report["breakevens"]) != (5200, 1300, [24960, 25040]):
            raise AssertionError("Unexpected six-leg payoff")


if __name__ == "__main__":
    main()
