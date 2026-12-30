"""Compare call and put premium changes against synthetic broker OI changes."""
import pandas as pd

from breezex import BreezeX


def snapshot():
    chain = pd.DataFrame({
        "Strike Price": [24950, 25000, 25050],
        "CE LTP": [135, 90, 60], "CE Previous Close": [130, 100, 60],
        "CE OI": [1100, 1200, 900], "CE Change in OI": [100, 200, 0],
        "PE LTP": [45, 110, 155], "PE Previous Close": [50, 100, None],
        "PE OI": [800, 750, 600], "PE Change in OI": [-200, -250, 100],
    })
    chain.attrs.update(stock_code="NIFTY", expiry="2026-12-29", atm=25000, spot=25000,
                       checked_at="2026-12-28T10:00:00+05:30")
    return chain


def main():
    report = BreezeX.calculate_oi_buildup(snapshot())
    strikes = report["strikes"]
    print(strikes[["Strike Price", "CE Buildup", "PE Buildup"]].to_string(index=False))
    if (strikes["CE Buildup"].tolist() != ["LONG_BUILDUP", "SHORT_BUILDUP", "NEUTRAL"]
            or strikes["PE Buildup"].tolist() != ["LONG_UNWINDING", "SHORT_COVERING", "UNAVAILABLE"]):
        raise AssertionError("Unexpected buildup classification")


if __name__ == "__main__":
    main()
