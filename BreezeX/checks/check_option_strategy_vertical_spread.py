"""Compare bull call and bear put debit spreads using synthetic quotes."""
from breezex import OptionStrategyEngine

if __package__:
    from .check_strategy_fno import market
else:
    from check_strategy_fno import market


def main():
    with market() as (_, client, _, _):
        engine = OptionStrategyEngine(expiry="CURRENT_WEEK")
        for direction, breakeven in (("BULL_CALL", 25030), ("BEAR_PUT", 24970)):
            draft = engine.vertical_spread("NIFTY", direction=direction, width=50)
            fixed = draft.pin_contracts(client, spot_price=25000)
            legs = fixed.resolve_legs(client)
            prices = {r["symbol"]: 100 if r["direction"] == "LONG" else 70 for r in legs.values()}
            report = fixed.get_expiry_payoff(client, premiums=prices)
            print(direction, report["max_profit"], report["max_loss"], report["breakevens"])
            if (report["max_profit"], report["max_loss"], report["breakevens"]) != (1300, 1950, [breakeven]):
                raise AssertionError("Unexpected vertical spread payoff")
        print("PASS offline vertical spreads")


if __name__ == "__main__":
    main()
