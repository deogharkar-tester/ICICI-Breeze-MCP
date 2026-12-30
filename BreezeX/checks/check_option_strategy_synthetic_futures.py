"""Compare long and short synthetic futures on an offline option chain."""
from breezex import OptionStrategyEngine

if __package__:
    from .check_strategy_fno import market
else:
    from check_strategy_fno import market


def main():
    engine = OptionStrategyEngine()
    with market() as (_, client, _, _):
        for direction, units in (("LONG", 65), ("SHORT", -65)):
            draft = engine.synthetic_futures("NIFTY", direction=direction)
            fixed = draft.pin_contracts(client, spot_price=25000)
            rows = fixed.resolve_legs(client)
            prices = {rows["call"]["symbol"]: 100, rows["put"]["symbol"]: 80}
            report = fixed.get_expiry_payoff(client, premiums=prices)
            print(fixed.name, "entry", report["synthetic_entry_price"], "net premium",
                  report["net_premium"], "breakeven", report["breakevens"])
            if (report["synthetic_entry_price"], report["tail_slope"], report["breakevens"]) != (
                    25020, units, [25020]):
                raise AssertionError("Unexpected synthetic futures payoff")


if __name__ == "__main__":
    main()
