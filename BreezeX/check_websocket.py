"""Short read-only connection check. No subscriptions or order requests."""
from time import sleep
from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX(auto_refresh=False)
    try:
        for attempt in (1, 2):
            status = client.ws_connect()
            if not status["connected"] or client.ws_connect() != status:
                raise SystemExit("Socket did not remain connected.")
            sleep(3)
            if not client.is_ws_connected():
                raise SystemExit("Socket dropped during check.")
            print("PASS connection", attempt, status["connected_at"], flush=True)
            client.ws_disconnect()
            if client.get_ws_status()["status"] != "disconnected":
                raise SystemExit("Unexpected status after disconnect.")
    finally:
        client.ws_disconnect()
    print("PASS disconnect and manual reconnect")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as exc:
        raise SystemExit(f"{exc.status} — {exc}") from None
