"""Synthetic NSE shares and matching options. No holdings reads or orders."""
from zipfile import ZipFile

from breezex import OptionStrategyEngine

if __package__:
    from .check_strategy_fno import market
    from ._fixtures import fixture
else:
    from check_strategy_fno import market
    from _fixtures import fixture


def stock_options(target, timeout):
    fixture(target, timeout)
    with ZipFile(target) as archive:
        files = {key: archive.read(key) for key in archive.namelist()}
    files["FONSEScripMaster.txt"] += b"""7,RELIND,RELIANCE,500,5,OPTSTK,29-Dec-2026,1200,CE
8,RELIND,RELIANCE,500,5,OPTSTK,29-Dec-2026,1250,CE
9,RELIND,RELIANCE,500,5,OPTSTK,29-Dec-2026,1150,PE
"""
    with ZipFile(target, "w") as archive:
        for key, data in files.items():
            archive.writestr(key, data)


def main():
    engine = OptionStrategyEngine()
    with market(download=stock_options) as (_, client, _, _):
        for build, key, root in ((engine.covered_call, "short_call", 1180),
                                 (engine.protective_put, "long_put", 1220)):
            draft = build("RELIANCE", stock_entry=1200, shares=500, strike="OTM")
            fixed = draft.pin_contracts(client, spot_price=1200)
            rows = fixed.resolve_legs(client)
            report = fixed.get_expiry_payoff(client, premiums={rows[key]["symbol"]: 20})
            print(fixed.name, report["max_profit"], report["max_loss"], report["breakevens"])
            if report["breakevens"] != [root]:
                raise AssertionError("Incorrect stock and option breakeven")


if __name__ == "__main__":
    main()
