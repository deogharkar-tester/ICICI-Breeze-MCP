"""Offline Phase 6 integration check. No login, account access or live writes."""
from datetime import datetime
from queue import Empty, Queue
from tempfile import TemporaryDirectory
from unittest.mock import patch

from breezex import BreezeX, DuplicateOrderError, ValidationError
from breezex.trading_calendar import IST
if __package__:
    from ._fixtures import fixture
else:
    from _fixtures import fixture


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def lifecycle(client):
    require(client.get_trading_mode() == "PAPER", "Unsafe default mode")
    try:
        client.set_trading_mode("LIVE")
    except ValidationError:
        pass
    else:
        raise AssertionError("Missing confirmation guard")
    args = dict(tradingsymbol="RELIANCE", exchange="NSE", transaction_type="BUY",
                quantity=5, order_type="LIMIT", price=100)
    preview = client.validate_order(**args)
    require(preview.lot_size == 1 and preview.market_open, "Preview mismatch")
    events = Queue()
    client.subscribe_order_updates(events.put, mode="PAPER")
    try:
        entry = client.place_order(**args, paper_price=101, idempotency_key="entry")
        require(client.place_order(**args, idempotency_key="entry") == entry, "Keyed replay")
        try:
            client.place_order(**args)
        except DuplicateOrderError as error:
            require(error.order_id == entry, "Wrong duplicate ID")
        else:
            raise AssertionError("Duplicate guard failed")
        require(client.wait_for_order(entry, timeout=0) is None, "Premature fill")
        client.modify_order(entry, price=101, paper_price=101)
        require(client.wait_for_order(entry, timeout=0)["filled_quantity"] == 5, "Entry fill")
        require(client.get_execution_price(entry) == 101, "Execution price")
        print("PASS validation, mode guards, placement, duplicate protection, modification and tracking")

        sell = dict(tradingsymbol="RELIANCE", exchange="NSE", transaction_type="SELL", quantity=5)
        stop = client.place_stoploss_order(**sell, trigger_price=96, price=95, paper_price=101)
        target = client.place_target_order(**sell, target_price=115, paper_price=101)
        require(client.trailing_stoploss(stop, trail_amount=5, paper_price=110) == stop, "Trailing")
        require(client.trailing_stoploss(stop, trail_amount=5, paper_price=108) is None, "Loosened stop")
        require(client.get_paper_order(stop)["order"].trigger_price == 105, "Trigger mismatch")
        try:
            client.exit_position("RELIANCE", price=108, paper_price=108)
        except ValidationError:
            pass
        else:
            raise AssertionError("Conflicting exit accepted")
        client.cancel_order(target)
        require(client.cancel_all_orders() == [stop], "Batch cancellation")
        require(client.get_order_status(stop) == "CANCELLED", "Stop still active")
        print("PASS target, trailing stop, conflict detection and single/batch cancellation")

        part = client.exit_position("RELIANCE", quantity=2, price=107, paper_price=108)
        require(client.get_order_status(part) == "FILLED", "Partial exit")
        final = client.exit_all_positions({"RELIANCE": 109}, paper_prices={"RELIANCE": 110})
        require(client.get_order_details(final["RELIANCE"])["filled_quantity"] == 3, "Remaining units")
        require(client.exit_all_positions({}) == {}, "Nonzero residual position")
        trades = client.get_tradebook()
        require(trades.quantity.tolist() == [5, 2, 3] and trades.action.tolist() == ["BUY","SELL","SELL"],
                "Trade reconciliation")
        print("PASS partial and full exits, three fills reconciled to zero net units")

        expected = [(entry, "OPEN"), (entry, "FILLED"), (stop, "TRIGGER_PENDING"),
                    (target, "OPEN"), (stop, "TRIGGER_PENDING"), (target, "CANCELLED"),
                    (stop, "CANCELLED"), (part, "FILLED"), (final["RELIANCE"], "FILLED")]
        for pair in expected:
            event = events.get(timeout=2)
            require((event["order_id"], event["status"]) == pair, "Unexpected callback order")
        stats = client.get_order_update_status()
        require(stats["received"] == len(expected) and not stats["dropped"] and
                not stats["callback_errors"], "Notification loss")
    except Empty:
        raise AssertionError("Missing paper notification") from None
    finally:
        client.unsubscribe_order_updates()
    require(client.get_order_update_status()["status"] == "disconnected", "Cleanup")
    print("PASS nine ordered notifications and subscription cleanup")


def main():
    fixed = datetime(2026, 12, 28, 10, tzinfo=IST)
    with (TemporaryDirectory() as root,
          patch("breezex.instrument_master._download", side_effect=fixture),
          patch("breezex.trading_calendar._now", return_value=fixed),
          patch("breezex.api.fetch", side_effect=AssertionError("Broker read")) as read,
          patch("breezex.placement.HTTPSConnection", side_effect=AssertionError("Broker write")) as write,
          patch("socket.socket.connect", side_effect=AssertionError("Network connection")) as connect):
        client = BreezeX(api_key="local", api_secret="local", session_token="local", instrument_dir=root)
        lifecycle(client)
        for operation in (read, write, connect):
            operation.assert_not_called()
    print("PASS Phase 6 offline lifecycle. No broker requests.")


if __name__ == "__main__":
    main()
