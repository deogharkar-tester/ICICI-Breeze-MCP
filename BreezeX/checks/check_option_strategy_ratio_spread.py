"""Compare four 1:2 spreads using synthetic contracts and premiums."""
from breezex import OptionStrategyEngine

if __package__:
    from .check_strategy_fno import market
else:
    from check_strategy_fno import market


def main():
    engine = OptionStrategyEngine()
    with market() as (_, client, _, _):
        for instrument, roots in (("CE", [25020, 25080]), ("PE", [24920, 24980])):
            for direction in ("RATIO", "BACKSPREAD"):
                plan = engine.ratio_spread("NIFTY", instrument=instrument, direction=direction)
                fixed = plan.pin_contracts(client, spot_price=25000)
                rows = fixed.resolve_legs(client)
                prices = {r["symbol"]: 100 if r["strike"] == 25000 else 40 for r in rows.values()}
                report = fixed.get_expiry_payoff(client, premiums=prices)
                print(plan.name, "max profit", report["max_profit"], "max loss", report["max_loss"],
                      "breakevens", report["breakevens"])
                if report["breakevens"] != roots:
                    raise AssertionError("Unexpected ratio spread breakevens")


if __name__ == "__main__":
    main()
