"""Offline Delta selection using a synthetic master and signed sample Deltas."""
from breezex import OptionStrategyEngine

if __package__:
    from .check_strategy_fno import market
else:
    from check_strategy_fno import market


def main():
    with market() as (_, client, _, _):
        plan = OptionStrategyEngine().build_multileg_strategy("Practice", "NIFTY", legs={
            "call": dict(instrument="CE", direction="SHORT", delta=0.30, tolerance=0.05),
            "put": dict(instrument="PE", direction="SHORT", delta=0.30, tolerance=0.05),
        })
        names = plan.get_delta_candidates(client)
        deltas = dict(zip(names["call"], [0.72, 0.50, 0.32], strict=True))
        deltas.update(zip(names["put"], [-0.28, -0.50, -0.68], strict=True))
        rows = plan.resolve_legs(client, deltas=deltas)
        for row in rows.values():
            print(row["symbol"], "target", row["target_delta"], "selected", row["delta"])
        if [row["strike"] for row in rows.values()] != [25050, 24950]:
            raise AssertionError("Unexpected Delta selection")
        print("PASS offline Delta selection")


if __name__ == "__main__":
    main()
