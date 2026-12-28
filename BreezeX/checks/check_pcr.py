"""Compare aggregate and per-strike PCR from one read-only NIFTY snapshot."""
from math import isclose

from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX()
    atm, chain = client.get_advanced_option_chain("NIFTY")
    print("Expiry", chain.attrs["expiry"], "ATM", atm)
    for radius in (None, 5, 0):
        report = client.calculate_pcr(chain, radius)
        rows = report["strikes"]
        print("Strikes", len(rows), "OI PCR", report["oi_pcr"], "Volume PCR", report["volume_pcr"])
        for label in ("OI", "Volume"):
            pairs = rows.loc[rows.Status.eq("paired"), ["CE " + label, "PE " + label]].dropna()
            calls, puts = pairs.sum()
            ratio = report[label.lower() + "_pcr"]
            if (not calls and ratio is not None) or (calls and not isclose(ratio, puts / calls)):
                raise SystemExit("PCR totals differ.")
            for index, (call, put) in pairs.iterrows():
                if call and not isclose(rows.at[index, label + " PCR"], put / call):
                    raise SystemExit("Strike PCR differs.")
    print("PASS matched PCR totals and strike ratios")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
