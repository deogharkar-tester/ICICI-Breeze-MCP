"""Read-only comparison of overlapping NIFTY requests and daily coverage."""
from time import sleep

from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX()
    for tf, expected in [(1, 1125), (5, 225), ("DAY", 3)]:
        frame = client.get_long_term_historical_data(
            "NIFTY", "INDEX", tf, "2026-12-22", "2026-12-24")
        print(tf, len(frame), frame.attrs["history"])
        if (len(frame) != expected or frame.attrs["history"]["missing_by_date"]
                or not frame.timestamp.is_unique or not frame.timestamp.is_monotonic_increasing):
            raise SystemExit("Unexpected NIFTY coverage.")
        if tf != "DAY":
            sleep(2)
    print("PASS historical ranges")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
