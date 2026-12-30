"""Synthetic call spread. No broker requests or orders."""
if __package__:
    from .check_option_strategy_capital import market, spread
else:
    from check_option_strategy_capital import market, spread


def main():
    with market() as (_, client, _, _):
        plan = spread().pin_contracts(client, spot_price=25000)
        rows = plan.resolve_legs(client)
        premiums = {rows["lower"]["symbol"]: 100, rows["upper"]["symbol"]: 70}
        report = plan.get_expiry_payoff(client, premiums=premiums)
        for key in ("max_profit", "max_loss", "breakevens"):
            print(key, report[key])
        if (report["max_profit"], report["max_loss"], report["breakevens"]) != (1300, 1950, [25030]):
            raise AssertionError("Unexpected spread payoff")
        print("PASS offline expiry payoff")


if __name__ == "__main__":
    main()
