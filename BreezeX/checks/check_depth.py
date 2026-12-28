"""Read-only REST depth check for cash, index, futures and options."""
from time import sleep

from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX()
    strike = client.get_nearest_strike("NIFTY", client.get_ltp_data("NIFTY")["NIFTY"])
    for name in ["RELIANCE", "NIFTY", client.get_future_script("NIFTY"),
                 client.get_option_symbol("NIFTY", 0, strike, "CE")]:
        sleep(2)
        frame = client.get_market_depth(name, levels=5)
        print(frame.head(1).to_string(index=False))
        deeper = frame.iloc[1:]
        fields = ["bid", "ask", "bid_quantity", "ask_quantity", "spread"]
        if (frame.level.tolist() != [1, 2, 3, 4, 5] or
                not deeper.status.eq("unsupported").all() or not deeper[fields].isna().all().all()):
            raise SystemExit("Unexpected depth levels.")
    print("PASS REST depth checks")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
