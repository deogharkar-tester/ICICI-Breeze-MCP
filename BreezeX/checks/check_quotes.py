"""Read-only broker check for advanced quotes."""
from time import sleep

from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX()
    spot = client.get_advanced_quote("NIFTY")
    strike = client.get_nearest_strike("NIFTY", spot["ltp"])
    names = ["RELIANCE", "NIFTY", client.get_future_script("NIFTY"),
             client.get_option_symbol("NIFTY", 0, strike, "CE")]
    sleep(2)
    frame = client.get_quotes_df(names)
    print(frame[["trading_symbol", "ltp", "last_trade_time", "age_seconds",
                 "freshness", "spread", "open_interest"]].to_string(index=False))
    if (frame.trading_symbol.tolist() != names or not frame.ltp.gt(0).all()
            or frame.checked_at.nunique() != 1 or frame.last_trade_time.isna().any()):
        raise SystemExit("Unexpected quote data.")
    print("PASS mixed quotes and timestamps")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
