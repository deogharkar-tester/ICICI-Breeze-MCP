"""Read-only streaming checks before and after a forced local transport drop."""
import argparse
from threading import Event
from time import monotonic, sleep

from breezex import BreezeX, BreezeXError

FEEDS = {"quote": ["NIFTY", "RELIANCE"], "depth": ["RELIANCE"]}


def require(ok, message):
    if not ok:
        raise SystemExit("FAIL " + message)


def observe(client, events, seconds, stage):
    deadline = monotonic() + seconds
    pending = set(events) | {"NIFTY candles"}
    while True:
        require(client.is_ws_connected(), "Unexpected disconnect during observation")
        for feed, names in FEEDS.items():
            report = client.get_live_freshness(names, feed=feed)
            for name, row in report.items():
                key = f"{feed} {name}"
                require(row["token"] is not None, f"Missing route for {key}")
                if not row["is_fresh"] or not events[key].is_set():
                    continue
                if feed == "quote":
                    require(client.get_cached_ltp(name) > 0, "Invalid price")
                else:
                    book = client.get_cached_depth(name)
                    require(book is not None and 1 <= len(book) <= 5, "Invalid depth")
                pending.discard(key)
        bars = client.get_live_candles("NIFTY")
        if not bars.empty:
            bar = bars.iloc[-1]
            require(bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high
                    and bar.tick_count > 0, "Invalid candle")
            pending.discard("NIFTY candles")
        if not pending or monotonic() >= deadline:
            break
        sleep(.2)
    print(stage, "unverified " + ", ".join(sorted(pending)) if pending else "PASS delivery")
    return pending


def validate(client, seconds):
    events = {f"{feed} {name}": Event() for feed, names in FEEDS.items() for name in names}
    try:
        client.set_tick_callback(lambda tick: events["quote " + tick["trading_symbol"]].set())
        client.set_depth_callback(lambda book: events["depth " + book["trading_symbol"]].set())
        plan = {feed: client.get_ws_tokens(names, feed=feed) for feed, names in FEEDS.items()}
        client.ws_connect(auto_reconnect=True, max_retries=2)
        for feed, names in FEEDS.items():
            require(client.ws_subscribe(names, feed=feed) == plan[feed], "Join mismatch")
            require(not client.ws_subscribe(names, feed=feed), "Duplicate join")
        pending = observe(client, events, seconds, "Before recovery")
        old = client._stream.socket
        old.eio.disconnect()  # Test-only interruption. Public disconnect cancels retries.
        for event in events.values():
            event.clear()
        deadline = monotonic() + 35
        while monotonic() < deadline:
            status = client.get_ws_status()["status"]
            if status == "connected" and client._stream.socket is not old:
                break
            require(status != "failed", "Reconnect attempts failed")
            sleep(.1)
        else:
            raise SystemExit("FAIL Reconnect timed out")
        require(client.get_ws_subscriptions() == plan, "Restored rooms differ")
        pending |= observe(client, events, seconds, "After recovery")
        for stats in (client.get_tick_stats(), client.get_depth_stats()):
            print(stats)
            require(not any(stats[k] for k in ("invalid", "callback_errors", "dropped_callbacks")),
                    "Invalid packets or callback delivery errors")
        require(client.ws_unsubscribe_all(feed="depth") == 1, "Depth leave failed")
        require(client.get_cached_depth("RELIANCE") is None, "Depth cache survived leave")
        require(client.ws_unsubscribe_all() == 2, "Quote leaves failed")
        require(not any(client.get_cached_ltp_data(FEEDS["quote"]).values()), "Quote cache survived leave")
    finally:
        client.ws_disconnect()
    require(client.get_ws_status()["status"] == "disconnected", "Cleanup failed")
    print("PASS connection, local joins, recovery, leaves and cleanup")
    return pending


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=4, help="Observation limit per connection")
    parser.add_argument("--require-data", action="store_true", help="Fail if either observation lacks delivery")
    args = parser.parse_args()
    if not 1 <= args.seconds <= 300:
        parser.error("Use 1 to 300 seconds.")
    if validate(BreezeX(), args.seconds) and args.require_data:
        raise SystemExit("FAIL Incomplete streaming coverage")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as error:
        raise SystemExit(error.status) from None
