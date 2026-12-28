"""Check the current NSE/NFO snapshot. Optionally export to a new CSV file."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd
from breezex import BreezeX, BreezeXError


def verify_csv(df, path):
    df.to_csv(path, index=False, mode="x")
    saved = pd.read_csv(path, dtype=str, keep_default_na=False)
    if (saved.columns.tolist() != df.columns.tolist() or len(saved) != len(df)
            or saved.token.tolist() != df.token.tolist()
            or saved.trading_symbol.tolist() != df.trading_symbol.tolist()):
        raise SystemExit("CSV verification failed.")
    print("CSV verified", len(saved), "rows")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, help="New CSV path. Existing files are preserved.")
    parser.add_argument("--all", action="store_true", help="Resolve every listed, unexpired derivative")
    args = parser.parse_args()
    t = BreezeX()
    df = t.instrument_df
    info = t.get_instrument_status()
    print("Snapshot", info["status"], df.shape)
    for key in ("nse", "nfo"):
        source = pd.read_csv(info[key]["path"], dtype=str, keep_default_na=False)
        segment = df[df.exchange == key.upper()]
        if segment.token.tolist() != source.Token.tolist() or segment.stock_code.tolist() != source.ShortName.str.upper().tolist():
            raise SystemExit("Source identifiers differ.")
        print(key.upper(), len(segment), "identifiers verified")
        if key == "nfo":
            if (segment.lot_size.tolist() != source.LotSize.astype(int).tolist()
                    or segment.tick_size.tolist() != (source.TickSize.astype(int) / 100).tolist()):
                raise SystemExit("Contract metadata mismatch.")
            if args.all:
                from breezex.contracts import today
                active = segment[segment.expiry >= pd.Timestamp(today())]
                for row in active.itertuples():
                    contract = t._contract(row.trading_symbol)
                    if (contract["symbol"] != row.stock_code or contract["expiry"] != row.expiry.date()
                            or (contract["strike"] or 0) != (0 if pd.isna(row.strike_price) else row.strike_price)
                            or contract["side"] != {"CE": "call", "PE": "put"}.get(row.option_type)):
                        raise SystemExit("Contract resolution mismatch.")
                print("NFO symbols resolved", len(active))
    print(t.search_instrument("NIFTY", "NFO", instrument_type="FUTURE")
          .sort_values("expiry")[["trading_symbol", "lot_size", "tick_size", "token"]].to_string(index=False))
    if args.export:
        verify_csv(df, args.export)
    else:
        with TemporaryDirectory() as folder:
            verify_csv(df, Path(folder) / "test.csv")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
    except FileExistsError:
        raise SystemExit("Choose a new CSV filename.") from None
