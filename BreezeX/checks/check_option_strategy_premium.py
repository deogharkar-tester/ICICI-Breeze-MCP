"""Select a premium from synthetic option quotes without broker access."""
from breezex import OptionStrategyEngine

if __package__:
    from .check_strategy_fno import market
else:
    from check_strategy_fno import market


def main():
    with market() as (_, client, _, _):
        draft = OptionStrategyEngine().build_strategy("Practice", "NIFTY")
        draft = draft.add_leg("call", instrument="CE", direction="LONG", premium=100)
        symbols = draft.get_premium_candidates(client)["call"]
        prices = dict(zip(symbols, [130, 102, 95], strict=True))
        capped = draft.update_leg("call", premium_rule="AT_MOST")
        for plan, expected in ((draft, 25000), (capped, 25050)):
            row = plan.resolve_legs(client, premiums=prices)["call"]
            print(row["premium_rule"], row["symbol"], row["premium"])
            if row["strike"] != expected:
                raise AssertionError("Unexpected premium selection")
        print("PASS offline premium selection")


if __name__ == "__main__":
    main()
