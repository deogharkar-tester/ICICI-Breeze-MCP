"""Run all seven read-only Phase 3 broker checks in one process."""
from pathlib import Path
from runpy import run_path
from time import sleep

from breezex import BreezeXError


CHECKS = ("ltp", "quotes", "depth", "history", "timeframes", "history_cache", "expired")


def main():
    failures = []
    for index, check in enumerate(CHECKS):
        if index:
            sleep(3)
        print(f"\nChecking {check}", flush=True)
        try:
            run_path(str(Path(__file__).with_name(f"check_{check}.py")))["main"]()
        except (BreezeXError, SystemExit, AssertionError) as error:
            failures.append(check)
            print("FAIL", check, getattr(error, "status", str(error)), flush=True)
    print(f"\n{len(CHECKS) - len(failures)}/{len(CHECKS)} Phase 3 checks passed")
    if failures:
        raise SystemExit("Failed checks — " + ", ".join(failures))


if __name__ == "__main__":
    main()
