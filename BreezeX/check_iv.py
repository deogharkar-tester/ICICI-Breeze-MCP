"""Read-only snapshot and independent Black-Scholes repricing. Rates are illustrative."""
from math import exp, log, sqrt, isclose
from statistics import NormalDist

from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX()
    rate, dividend = .06, 0.0
    frame = client.get_iv_chain("NIFTY", expiry=0, num_strikes=5,
                                risk_free_rate=rate, dividend_yield=dividend)
    meta = frame.attrs
    spot, years = meta["spot"], meta["time_to_expiry_years"]
    print("Snapshot", meta["as_of"], "Expiry", meta["expiry_time"], "ATM", meta["atm"])
    print("Illustrative IVs from LTP. Trades may be stale or asynchronous.")
    print(frame[["Strike Price", "CE IV", "PE IV", "CE IV Status", "PE IV Status"]].to_string(index=False))
    cdf = NormalDist().cdf
    checked = 0
    for side, sign in (("CE", 1), ("PE", -1)):
        for _, row in frame.iterrows():
            if row[side + " IV Status"] != "ok":
                continue
            k, iv = row["Strike Price"], row[side + " IV"]
            d1 = (log(spot/k) + (rate-dividend+iv**2/2)*years) / (iv*sqrt(years))
            d2 = d1 - iv*sqrt(years)
            price = sign*(spot*exp(-dividend*years)*cdf(sign*d1) - k*exp(-rate*years)*cdf(sign*d2))
            if not isclose(price, row[side + " LTP"], rel_tol=0, abs_tol=1e-7):
                raise SystemExit("IV repricing mismatch.")
            checked += 1
    if not checked or meta["atm_iv"] is None:
        raise SystemExit("Insufficient valid premiums to check ATM IV.")
    print("ATM CE, PE and mean", *(f"{meta[k]:.2%}" for k in ("atm_ce_iv", "atm_pe_iv", "atm_iv")))
    print("PASS repriced", checked, "legs")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
