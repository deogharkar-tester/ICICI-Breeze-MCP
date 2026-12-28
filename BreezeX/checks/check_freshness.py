"""Watch local feed health for six seconds without placing orders."""
from time import sleep

from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX()
    feeds = {"quote": ["NIFTY", "RELIANCE"], "depth": ["RELIANCE"]}
    try:
        client.ws_connect(auto_reconnect=True)
        for feed, names in feeds.items():
            client.ws_subscribe(names, feed=feed)
        previous = {}
        for second in range(7):
            if second:
                sleep(1)
            for feed, names in feeds.items():
                report = client.get_live_freshness(names, feed=feed, max_age_seconds=3)
                for name, row in report.items():
                    key = feed, name
                    if previous.get(key) != row["status"]:
                        print(second, feed, name, row["status"], flush=True)
                        previous[key] = row["status"]
        print("Quote updates", client.get_tick_stats()["received"],
              "Depth updates", client.get_depth_stats()["received"])
    finally:
        client.ws_disconnect()


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as error:
        raise SystemExit(error.status) from None
