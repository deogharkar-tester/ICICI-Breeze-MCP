"""Fetch the ICICI NSE and NFO master files without account credentials."""
from breezex import InstrumentMasterError, download_instrument_master


if __name__ == "__main__":
    try:
        result = download_instrument_master()
    except InstrumentMasterError as error:
        raise SystemExit(f"{error.status} — {error}") from None
    for market in ("nse", "nfo"):
        item = result[market]
        print(market.upper(), item["rows"], "rows", item["archive_timestamp"], item["path"])
