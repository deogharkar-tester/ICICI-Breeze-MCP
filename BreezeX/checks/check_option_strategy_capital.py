"""Estimate a synthetic call spread without sending any account requests."""
from breezex import OptionStrategyEngine

if __package__:
    from .check_strategy_fno import market
else:
    from check_strategy_fno import market


def spread():
    return OptionStrategyEngine().build_multileg_strategy("Practice", "NIFTY", legs={
        "lower": dict(instrument="CE", direction="LONG", strike="ATM"),
        "upper": dict(instrument="CE", direction="SHORT", strike="OTM"),
    })


def main():
    with market() as (_, client, _, _):
        plan = spread().pin_contracts(client, spot_price=25000)
        rows = plan.resolve_legs(client)
        prices = {rows["lower"]["symbol"]: 100, rows["upper"]["symbol"]: 70}
        report = plan.estimate_capital(client, premiums=prices, margin_per_lot={"upper": 12000},
                                       buffer_percent=10, available_capital=20000)
        for field in ("premium_paid", "premium_received", "short_margin", "base_capital",
                      "buffer_amount", "capital_required", "shortfall"):
            print(field, report[field])
        if report["capital_required"] != 20350 or report["shortfall"] != 350:
            raise AssertionError("Unexpected funding estimate")
        print("PASS offline strategy capital estimate")


if __name__ == "__main__":
    main()
