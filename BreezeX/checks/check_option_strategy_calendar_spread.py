"""Offline calendar and diagonal examples with two synthetic expiries."""
from zipfile import ZipFile

from breezex import OptionStrategyEngine

if __package__:
    from .check_strategy_fno import ladder, market
else:
    from check_strategy_fno import ladder, market


def expiries(target, timeout):
    ladder(target, timeout)
    with ZipFile(target) as archive:
        files = {key: archive.read(key) for key in archive.namelist()}
    key = "FONSEScripMaster.txt"
    files[key] = files[key].replace(b"50,5,OPTIDX,05-Jan-2027", b"65,5,OPTIDX,05-Jan-2027")
    files[key] += b"""12,NIFTY,NIFTY 50,65,5,OPTIDX,05-Jan-2027,24950,PE
13,NIFTY,NIFTY 50,65,5,OPTIDX,05-Jan-2027,25000,PE
"""
    with ZipFile(target, "w") as archive:
        for key, data in files.items():
            archive.writestr(key, data)


def main():
    engine = OptionStrategyEngine()
    with market(download=expiries) as (_, client, _, _):
        for plan in (engine.calendar_spread("NIFTY"),
                     engine.calendar_spread("NIFTY", instrument="PE", strikes=[25000, 24950])):
            fixed = plan.pin_contracts(client, spot_price=25000)
            rows = fixed.resolve_legs(client)
            prices = {rows["near"]["symbol"]: 70, rows["far"]["symbol"]: 100}
            pnl = fixed.get_near_expiry_pnl(client, premiums=prices, settlement=25000, far_price=45)
            print(plan.name, rows["near"]["expiry"], rows["far"]["expiry"], pnl)
            if pnl != 975:
                raise AssertionError("Unexpected scenario P&L")


if __name__ == "__main__":
    main()
