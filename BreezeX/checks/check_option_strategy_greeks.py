"""Compare synthetic futures and straddle exposures without credentials."""
from math import isclose

from breezex import OptionStrategyEngine, greeks

if __package__:
    from .check_strategy_fno import market
else:
    from check_strategy_fno import market


def main():
    engine = OptionStrategyEngine(risk_free_rate=0.06)
    with market() as (_, client, _, _):
        for plan in (engine.straddle("NIFTY"), engine.synthetic_futures("NIFTY")):
            report = plan.get_strategy_greeks(client, spot_price=25000, iv=0.20)
            print(plan.name, {key: round(report[key], 6) for key in greeks.NAMES})
            for key in greeks.NAMES:
                expected = sum(row["per_unit"][key] * row["units"] for row in report["legs"].values())
                if not isclose(report[key], expected, abs_tol=1e-10):
                    raise AssertionError(key)
        if not isclose(report["delta"], 65) or report["gamma"] or report["vega"]:
            raise AssertionError("Unexpected synthetic exposure")


if __name__ == "__main__":
    main()
