"""Check strike ladders and tick sizes locally after normal cache initialization."""
import argparse
import csv
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from breezex import BreezeX, BreezeXError
from breezex.contracts import master_date, today


def verify(client, file):
    ladders = defaultdict(set)
    count = 0
    cutoff = today()
    with Path(file).open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            day = master_date(row["ExpiryDate"])
            if day < cutoff:
                continue
            name = row["ExchangeCode"]
            if row["InstrumentName"].startswith("FUT"):
                symbol = client.get_future_script(name, day)
            else:
                side = row["OptionType"]
                strike = row["StrikePrice"]
                ladders[name, day, side].add(float(strike))
                symbol = client.get_option_symbol(name, day, strike, side)
            expected = Decimal(row["TickSize"]) / 100
            if expected <= 0 or Decimal(str(client.get_tick_size(symbol))) != expected:
                raise SystemExit(f"Tick mismatch for {symbol}")
            count += 1
    if not count or not ladders:
        raise SystemExit("No usable contracts.")
    for (name, day, side), values in ladders.items():
        if client.get_available_strikes(name, day, side) != sorted(values):
            raise SystemExit(f"Strike mismatch for {name} {day} {side}")
    print("NFO ticks verified", count)
    print("Expiry and side strike ladders verified", len(ladders))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    t = BreezeX()
    info = t.get_instrument_status()
    if not info["available"]:
        raise SystemExit("No validated master available.")
    print("Cache", info["status"], "NFO source", info["nfo"]["archive_timestamp"])
    for name in ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "RELIANCE", "BANDHANBNK"):
        print(name, "interval", t.get_strike_interval(name),
              "option tick", t.get_tick_size(name, opt_fut="OPTION"),
              "future tick", t.get_tick_size(name, opt_fut="FUTURE"))
    print("RELIANCE cash tick", t.get_tick_size("RELIANCE"))
    print("Nearest NIFTY strike to 25280", t.get_nearest_strike("NIFTY", 25280))
    print("Rounded to 0.05", t.round_to_tick_size("101.025", "0.05"))
    if args.all:
        verify(t, info["nfo"]["path"])


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
