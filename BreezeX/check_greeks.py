"""Read-only check of all five Greeks by independent central price differences."""
from math import exp, log, sqrt, isclose
from statistics import NormalDist

from breezex import BreezeX, BreezeXError


def differences(s, k, t, v, r, q, sign):
    cdf = NormalDist().cdf

    def price(spot=s, years=t, sigma=v, rate=r):
        w = sigma * sqrt(years)
        d = (log(spot/k) + (rate-q+sigma**2/2)*years) / w
        return sign*(spot*exp(-q*years)*cdf(sign*d) - k*exp(-rate*years)*cdf(sign*(d-w)))

    h, dt, dv = s*1e-5, min(t*1e-4, 1e-5), min(v*1e-4, 1e-5)
    return dict(Delta=(price(s+h)-price(s-h))/(2*h),
                Gamma=(price(s+h)-2*price()+price(s-h))/h**2,
                Theta=(price(years=t-dt)-price(years=t+dt))/(2*dt*365),
                Vega=(price(sigma=v+dv)-price(sigma=v-dv))/(2*dv*100),
                Rho=(price(rate=r+1e-5)-price(rate=r-1e-5))/(2e-5*100))


def main():
    client = BreezeX()
    frame = client.get_greeks_chain("NIFTY", num_strikes=5, risk_free_rate=.06)
    m = frame.attrs
    print("Snapshot", m["as_of"], "expiry", m["expiry"], "illustrative annual rate 6%")
    checked = 0
    for side, sign in (("CE", 1), ("PE", -1)):
        for _, row in frame.iterrows():
            if row[side+" IV Status"] != "ok":
                continue
            expected = differences(m["spot"], row["Strike Price"], m["time_to_expiry_years"],
                                   row[side+" IV"], m["risk_free_rate"], m["dividend_yield"], sign)
            for key, value in expected.items():
                if not isclose(row[side+" "+key], value, rel_tol=2e-5, abs_tol=2e-7):
                    raise SystemExit(f"Mismatch for {side} {key}")
            checked += 1
        print(client.select_by_delta(frame, side, .30))
    print("PASS", checked, "legs and", checked*5, "sensitivities")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
