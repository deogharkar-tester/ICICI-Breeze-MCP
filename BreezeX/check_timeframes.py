"""Compare BreezeX candles with independent slices of one-minute history."""
from time import sleep

import pandas as pd

from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX()
    day = "2026-12-24"

    def fetch(minutes):
        return client.get_long_term_historical_data(
            "NIFTY", "INDEX", minutes, day, day, strict=True, completed_only=True, include_quality=True)

    source = fetch(1)
    if len(source) != 375:
        raise SystemExit("Unexpected one-minute coverage.")
    for minutes in (7, 15, 30, 60):
        sleep(2)
        actual = fetch(minutes)
        rows = []
        for start in range(0, len(source), minutes):
            part = source.iloc[start:start + minutes]
            rows.append(dict(timestamp=part.timestamp.iloc[0], open=part.open.iloc[0],
                             high=part.high.max(), low=part.low.min(), close=part.close.iloc[-1],
                             volume=part.volume.sum()))
        expected = pd.DataFrame(rows)
        pd.testing.assert_frame_equal(actual[expected.columns], expected, check_dtype=False,
                                      rtol=0, atol=1e-8)
        print("PASS", minutes, "minutes,", len(actual), "candles")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
