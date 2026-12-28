"""Offline trading mode check on a disposable client with dummy credentials."""
from breezex import BreezeX, ValidationError


def main():
    client = BreezeX(auto_refresh=False, api_key="local", api_secret="local", session_token="local")
    if client.get_trading_mode() != "PAPER":
        raise SystemExit("Unexpected default mode")
    print("Default", client.get_trading_mode())
    try:
        client.set_trading_mode("LIVE")
    except ValidationError:
        print("Unconfirmed LIVE selection rejected")
    else:
        raise SystemExit("Missing confirmation check")
    try:
        client.set_trading_mode("LIVE", confirm_live=True)
        if client.get_trading_mode() != "LIVE":
            raise SystemExit("Mode change failed")
        print("LIVE selected. No placement requested.")
    finally:
        client.set_trading_mode("PAPER")
    if client.get_trading_mode() != "PAPER":
        raise SystemExit("Mode reset failed")
    print("PASS returned to PAPER. No broker requests or orders.")


if __name__ == "__main__":
    main()
