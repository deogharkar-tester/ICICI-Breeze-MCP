"""Check shared instrument files without a broker login. Add --force to redownload."""
import argparse
from breezex import BreezeX, InstrumentMasterError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    client = BreezeX(auto_refresh=False)
    info = client.refresh_instruments(force=args.force)
    print(info["status"], "downloaded", info["downloaded_utc"])
    for key in ("nse", "nfo"):
        print(key.upper(), info[key]["rows"], "records, source timestamp", info[key]["archive_timestamp"])
    if info["error"]:
        raise SystemExit(info["error"])


if __name__ == "__main__":
    try:
        main()
    except InstrumentMasterError as exc:
        raise SystemExit(exc.status) from None
