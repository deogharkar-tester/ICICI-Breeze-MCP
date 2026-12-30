"""Replay hypothetical NIFTY prices on one fixed synthetic straddle."""
from breezex import OptionStrategyEngine

if __package__:
    from .check_strategy_fno import market
else:
    from check_strategy_fno import market


def main():
    with market() as (_, client, _, _):
        plan = OptionStrategyEngine(risk_free_rate=.06).straddle("NIFTY", strike=25000)
        prices = {r["symbol"]: 100 for r in plan.resolve_legs(client).values()}
        levels = [24700, 25000, 25300]
        grid = plan.scenario_analysis(client, levels, premiums=prices, iv=.20,
                                      days_forward=[0, 1], iv_shifts=[0, .02])
        expiry = plan.simulate_expiry(client, levels, premiums=prices)
        print(grid[["valuation_time", "iv_shift", "spot", "pnl"]].to_string(index=False))
        print(expiry[["spot", "pnl"]].to_string(index=False))
        if len(grid) != 12 or expiry.pnl.tolist() != [6500, -13000, 6500]:
            raise AssertionError("Unexpected simulation results")


if __name__ == "__main__":
    main()
