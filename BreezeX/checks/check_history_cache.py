"""Read-only historical cache check using an isolated temporary directory."""
from tempfile import TemporaryDirectory
from time import sleep

import pandas as pd

from breezex import BreezeX, BreezeXError


def main():
    with TemporaryDirectory() as folder:
        def load(last, **options):
            client = BreezeX(instrument_dir=folder, auto_refresh=False)
            frame = client.get_long_term_historical_data(
                "NIFTY", "INDEX", 15, "2026-12-22", last, strict=True,
                use_cache=True, **options)
            print(last, frame.attrs["history"])
            return frame

        first = load("2026-12-23")
        repeated = load("2026-12-23")
        pd.testing.assert_frame_equal(first, repeated)
        sleep(2)
        extended = load("2026-12-24")
        pd.testing.assert_frame_equal(first, extended.head(len(first)))
        sleep(2)
        refreshed = load("2026-12-24", refresh_cache=True)
        pd.testing.assert_frame_equal(extended, refreshed)
        results = [first, repeated, extended, refreshed]
        if [df.attrs["history"]["requests"] for df in results] != [1, 0, 1, 1]:
            raise SystemExit("Unexpected request counts.")
        print("PASS persistent reuse, extension and refresh")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
