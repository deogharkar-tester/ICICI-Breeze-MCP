"""Compare subscription identifiers to the NSE and NFO master without subscribing."""
from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX()
    symbol = "NIFTY"
    strike = client.get_nearest_strike(symbol, 25300)
    names = ["NIFTY", "BANKNIFTY", "RELIANCE", client.get_future_script(symbol),
             client.get_option_symbol(symbol, 0, strike, "CE"),
             client.get_option_symbol(symbol, 0, strike, "PE")]
    quotes = client.get_ws_tokens(names)
    depth = client.get_ws_tokens(names[2:], feed="depth")
    frame = client.instrument_df
    for name, token in quotes.items():
        matches = frame.loc[frame.trading_symbol == name, "token"]
        if len(matches) != 1 or token != "4.1!" + matches.item():
            raise SystemExit("Quote token mismatch.")
        if name in depth and depth[name] != "4.2!" + matches.item():
            raise SystemExit("Depth token mismatch.")
        print(name, token, depth.get(name, ""))
    if client.is_ws_connected():
        raise SystemExit("Unexpected socket connection.")
    print("PASS local token checks")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
