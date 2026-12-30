"""Offline two-leg selection using synthetic contracts and an explicit spot."""
from breezex import OptionStrategyEngine

if __package__:
    from .check_strategy_fno import market
else:
    from check_strategy_fno import market


def main():
    with market() as (_, client, _, _):
        draft = OptionStrategyEngine(expiry="CURRENT_WEEK").build_multileg_strategy(
            "Call spread", "NIFTY", legs={
                "lower": dict(instrument="CE", direction="LONG", strike="ATM"),
                "upper": dict(instrument="CE", direction="SHORT", strike="OTM"),
            })
        selected = draft.resolve_legs(client, spot_price=25000)
        for name, row in selected.items():
            print(name, row["symbol"], row["units"])
        if [row["strike"] for row in selected.values()] != [25000, 25050]:
            raise AssertionError("Unexpected strike selection")
        fixed = draft.pin_contracts(client, spot_price=25000)
        if fixed.to_automation_kwargs()["expiry"] != "2026-12-29":
            raise AssertionError("Unexpected expiry")
        print("PASS offline contract selection")


if __name__ == "__main__":
    main()
