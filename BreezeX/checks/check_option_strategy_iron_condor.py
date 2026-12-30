"""Offline four-leg iron condor using synthetic prices and contracts."""
from zipfile import ZipFile

from breezex import OptionStrategyEngine
if __package__:
    from .check_strategy_fno import ladder, market
else:
    from check_strategy_fno import ladder, market


def wings(target, timeout):
    ladder(target, timeout)
    with ZipFile(target) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    for token, (strike, side) in enumerate(((24900, "PE"), (24850, "PE"),
                                             (25100, "CE"), (25150, "CE")), 12):
        files["FONSEScripMaster.txt"] += (
            f"{token},NIFTY,NIFTY 50,65,5,OPTIDX,29-Dec-2026,{strike},{side}\n").encode()
    with ZipFile(target, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)


def main():
    with market(download=wings) as (_, client, _, _):
        draft = OptionStrategyEngine().iron_condor("NIFTY", expiry="CURRENT_WEEK")
        fixed = draft.pin_contracts(client, spot_price=25000)
        rows = fixed.resolve_legs(client)
        prices = {row["symbol"]: p for row, p in zip(rows.values(), [25, 35, 40, 30], strict=True)}
        for name, row in rows.items():
            print(name, row["symbol"], row["units"])
        report = fixed.get_expiry_payoff(client, premiums=prices)
        for key in ("max_profit", "max_loss", "breakevens"):
            print(key, report[key])
        if (report["max_profit"], report["max_loss"], report["breakevens"]) != (1300, 1950, [24930, 25070]):
            raise AssertionError("Unexpected iron condor payoff")
        print("PASS offline iron condor")


if __name__ == "__main__":
    main()
