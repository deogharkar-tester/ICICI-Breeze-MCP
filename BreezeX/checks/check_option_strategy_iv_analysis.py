"""Synthetic annual IVs for one underlying across strikes and expiries."""
import pandas as pd

from breezex import BreezeX


def snapshot(expiry="2026-12-29", atm_iv=.20):
    chain = pd.DataFrame({"Strike Price": [93, 100, 108],
                          "CE IV": [.24, atm_iv, .18], "PE IV": [.24, atm_iv, .18]})
    chain.attrs.update(stock_code="EXAMPLE", spot=100, atm=100, expiry=expiry,
                       as_of="2026-09-29T09:30", is_index=True, risk_free_rate=.06, dividend_yield=0.)
    return chain


def main():
    near = snapshot()
    far = snapshot("2027-01-05", .22)
    skew = BreezeX.calculate_iv_skew(near)
    term = BreezeX.calculate_iv_term_structure([near, far])
    print(skew["call"], skew["put"])
    print(f"Put minus call {100 * skew['put_call_skew']:.2f} IV points")
    print(term["shape"], term["curve"][["expiry", "atm_iv"]])
    if round(skew["put_call_skew"], 6) != .06 or term["shape"] != "RISING":
        raise AssertionError("Unexpected IV comparison")


if __name__ == "__main__":
    main()
