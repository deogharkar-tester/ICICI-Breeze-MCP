"""Read-only advanced NIFTY chain check."""
from breezex import BreezeX, BreezeXError


def main():
    atm, chain = BreezeX().get_advanced_option_chain("NIFTY")
    strikes = chain["Strike Price"]
    if (not strikes.is_unique or not strikes.is_monotonic_increasing
            or atm != strikes.loc[(strikes - chain.attrs["spot"]).abs().idxmin()]
            or len(chain) != chain.attrs["returned_strikes"]
            or not chain.Status.eq("paired").any()):
        raise SystemExit("Unexpected chain alignment.")
    print("Expiry", chain.attrs["expiry"], "Spot", chain.attrs["spot"], "ATM", atm)
    print(chain.Status.value_counts().to_string())
    i = strikes.searchsorted(atm)
    print(chain.iloc[max(0, i-2):i+3][["CE OI", "CE LTP", "Strike Price", "PE LTP", "PE OI", "Status"]]
          .to_string(index=False))


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
