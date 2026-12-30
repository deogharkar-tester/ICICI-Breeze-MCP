"""Export an interactive synthetic call spread to a new HTML file."""
from pathlib import Path
import sys
from tempfile import mkdtemp

if __package__:
    from .check_option_strategy_capital import market, spread
else:
    from check_option_strategy_capital import market, spread


def main(path):
    with market() as (_, client, _, _):
        plan = spread().pin_contracts(client, spot_price=25000)
        rows = plan.resolve_legs(client)
        prices = {rows["lower"]["symbol"]: 100, rows["upper"]["symbol"]: 70}
        report = plan.export_payoff_chart(client, path, premiums=prices,
                                          title="NIFTY call spread · Synthetic example")
        print(report.resolve().as_uri())


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else Path(mkdtemp(prefix="breezex-")) / "payoff.html")
