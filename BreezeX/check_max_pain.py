"""Cross-check the linear payout sweep against direct option-by-option sums."""
from decimal import Decimal
from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX()
    _, chain = client.get_advanced_option_chain("NIFTY")
    report = client.calculate_max_pain(chain)
    legs = [(Decimal(str(k)), int(c), int(p)) for k, c, p in
            chain[["Strike Price", "CE OI", "PE OI"]].itertuples(index=False, name=None)]
    expected = {}
    for price in sorted(k for k, _, _ in legs):
        calls = sum(max(price-k, 0)*c for k, c, _ in legs)
        puts = sum(max(k-price, 0)*p for k, _, p in legs)
        expected[float(price)] = (float(calls), float(puts), float(calls+puts))
    actual = report["payouts"]
    if (list(actual.itertuples(index=False, name=None)) != [(k, *v) for k, v in expected.items()]
            or report["max_pain"] != min(expected, key=lambda k: expected[k][2])):
        raise SystemExit("Payout comparison failed.")
    print("Expiry", report["expiry"], "ATM", report["atm"], "Max Pain", report["max_pain"])
    print(actual.nsmallest(5, "Total Payout").to_string(index=False))
    print("PASS", len(legs), "strike payouts")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
