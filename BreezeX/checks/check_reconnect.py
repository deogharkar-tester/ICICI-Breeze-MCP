"""Read-only integration check. Simulate transport loss on this client's socket."""
from time import monotonic, sleep

from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX()
    try:
        client.ws_connect(auto_reconnect=True, max_retries=2)
        client.ws_subscribe(["NIFTY", "RELIANCE"])
        client.ws_subscribe("RELIANCE", feed="depth")
        plan = client.get_ws_subscriptions()
        old = client._stream.socket
        old.eio.disconnect()  # Test only. Public ws_disconnect() cancels recovery.
        deadline = monotonic() + 35
        while monotonic() < deadline:
            state = client.get_ws_status()["status"]
            if state == "connected" and client._stream.socket is not old:
                if client.get_ws_subscriptions() != plan:
                    raise SystemExit("Subscription mismatch.")
                print("PASS. New connection and local joins restored. Tick delivery unverified.")
                return
            if state == "failed":
                break
            sleep(.1)
        raise SystemExit("Recovery did not complete.")
    finally:
        client.ws_disconnect()


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as error:
        raise SystemExit(error.status) from None
