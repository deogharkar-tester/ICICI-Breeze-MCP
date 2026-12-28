"""Compare BreezeX lot sizes with the cached ICICI NFO CSV. No order or quote requests."""
import argparse
import csv
from pathlib import Path

from breezex import BreezeX, BreezeXError
from breezex.contracts import master_date, today


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all", action="store_true", help="Verify every current or future dated NFO row")
    args = parser.parse_args()
    client = BreezeX()
    info = client.get_instrument_status()
    if not info["available"]:
        raise SystemExit("Refresh the NFO master first.")
    print("Cache", info["status"], "NFO source", info["nfo"]["archive_timestamp"])
    for name in ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "RELIANCE"):
        future = client.get_future_script(name)
        print(name, "option", client.get_expiry_date(name)[0], client.get_lot_size(name),
              "|", future, client.get_lot_size(tradingsymbol=future))
    if not args.all:
        return
    count = 0
    cutoff = today()
    with Path(info["nfo"]["path"]).open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            expiry = master_date(row["ExpiryDate"])
            if expiry < cutoff:
                continue
            name = row["ExchangeCode"]
            if row["InstrumentName"].startswith("FUT"):
                symbol = client.get_future_script(name, expiry)
            else:
                symbol = client.get_option_symbol(name, expiry, row["StrikePrice"], row["OptionType"])
            value = client.get_lot_size(symbol)
            if value != int(row["LotSize"]) or value <= 0:
                raise SystemExit(f"Lot mismatch for {symbol}")
            count += 1
    if not count:
        raise SystemExit("No contracts verified.")
    print("Verified NFO records", count)


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
