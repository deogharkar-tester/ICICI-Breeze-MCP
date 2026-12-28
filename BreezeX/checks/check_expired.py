"""Read-only checks of earlier NIFTY contracts, independent of active listings."""
from time import sleep

from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX(auto_refresh=False)
    cases = [("NIFTY 23 NOV 2026 FUT", "2026-11-23"),
             ("NIFTY 22 DEC 2026 25300 CE", "2026-12-22"),
             ("NIFTY 22 DEC 2026 25300 PE", "2026-12-22")]
    for index, (name, day) in enumerate(cases):
        for tf in (1, 5, "DAY"):
            if index or tf != 1:
                sleep(2)
            frame = client.get_expired_historical_data(name, tf, day, day)
            print(name, tf, len(frame), frame.attrs["history"]["missing_by_date"], flush=True)
            if (not frame.timestamp.is_unique or not frame.timestamp.is_monotonic_increasing
                    or not frame.timestamp.dt.strftime("%Y-%m-%d").eq(day).all()
                    or "open_interest" not in frame):
                raise SystemExit("Unexpected expired history.")
    print("PASS verified expired contracts")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
