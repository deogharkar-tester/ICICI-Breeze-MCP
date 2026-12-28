"""Validate one shared NIFTY snapshot. Use --full for six additional broker checks."""
import argparse
from math import isclose
from pathlib import Path
from runpy import run_path
from time import sleep
from unittest.mock import patch

import pandas as pd

from breezex import BreezeX, BreezeXError, api


def combined():
    client = BreezeX()
    atm, chain = client.get_advanced_option_chain("NIFTY")
    original = chain.copy(deep=True)
    rate = .06
    with patch.object(api, "fetch", side_effect=AssertionError("Unexpected additional broker read")):
        pcr = client.calculate_pcr(chain)
        pain = client.calculate_max_pain(chain)
        iv = client.calculate_iv_chain(chain, risk_free_rate=rate)
        greeks = client.calculate_greeks_chain(chain, risk_free_rate=rate)
        pd.testing.assert_frame_equal(chain, original)
        pd.testing.assert_frame_equal(iv, greeks[iv.columns])
        if original.attrs != chain.attrs or iv.attrs != greeks.attrs:
            raise AssertionError("Snapshot metadata changed.")
        for meta in (pcr, pain, iv.attrs, greeks.attrs):
            if any(meta[k] != chain.attrs[k] for k in ("expiry", "spot", "atm", "checked_at")):
                raise AssertionError("Snapshot identity changed.")
        if (pain["max_pain"] not in set(chain["Strike Price"]) or
                pcr["strike_count"] != len(chain) or iv.attrs["atm_iv"] is None):
            raise AssertionError("Incomplete analytics.")
        for side in ("CE", "PE"):
            pick = client.select_by_delta(greeks, side, .30)
            column = side + " Delta"
            if not isclose(pick["distance"], (greeks[column] - pick["target_delta"]).abs().min()):
                raise AssertionError("Delta selection mismatch.")
            symbol = client.get_option_symbol("NIFTY", pick["expiry"], pick["strike"], side)
            print("Nearest 0.30 absolute Delta", symbol, round(pick["delta"], 4))
        ce, pe, listed = client.ATM_Strike_Selection("NIFTY", chain.attrs["expiry"],
                                                   spot_price=chain.attrs["spot"])
        print("Listed ATM", listed, "snapshot ATM", atm)
    print("Snapshot", chain.attrs["checked_at"], "expiry", chain.attrs["expiry"], "strikes", len(chain))
    print("OI PCR", pcr["oi_pcr"], "volume PCR", pcr["volume_pcr"], "Max Pain", pain["max_pain"])
    print("ATM IV at illustrative 6% rate", format(iv.attrs["atm_iv"], ".2%"))
    print("PASS shared snapshot, no additional broker reads")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true")
    args = parser.parse_args()
    combined()
    if args.full:
        checks = ("option_chain", "strike_selection", "pcr", "max_pain", "iv", "greeks")
        for check in checks:
            sleep(3)
            print("Checking", check, flush=True)
            run_path(str(Path(__file__).with_name(f"check_{check}.py")))["main"]()
        print("PASS all six Phase 4 checks and shared snapshot")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
