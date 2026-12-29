"""Offline scheduled square-off with simulated orders and clock."""
from datetime import datetime
from tempfile import TemporaryDirectory
from unittest.mock import patch

from breezex import BreezeX, ValidationError
from breezex.trading_calendar import IST

if __package__:
    from ._fixtures import fixture
else:
    from _fixtures import fixture


def main():
    now = datetime(2026, 12, 28, 10, tzinfo=IST)
    with (TemporaryDirectory() as root,
          patch("breezex.instrument_master._download", side_effect=fixture),
          patch("breezex.trading_calendar._now", return_value=now) as clock,
          patch("breezex.squareoff.Timer") as timer,
          patch("breezex.api.fetch", side_effect=AssertionError("Unexpected broker request")),
          patch("socket.socket.connect", side_effect=AssertionError("Unexpected connection"))):
        client = BreezeX(api_key="a", api_secret="b", session_token="c", instrument_dir=root)
        args = dict(exchange="NSE", transaction_type="BUY", order_type="LIMIT", paper_price=100)
        client.place_order("RELIANCE", quantity=5, price=100, **args)
        pending = client.place_order("RELIANCE", quantity=2, price=90, **args)
        clock.return_value = client.set_auto_squareoff(time="15:15", paper_prices={"RELIANCE": 101})
        timer.call_args.args[1]()
        result = client.get_squareoff_status()
        if not result["verified_flat"] or not result["locked"] or result["cancelled"] != [pending]:
            raise AssertionError(result)
        try:
            client.place_order("RELIANCE", quantity=1, price=99, **args)
        except ValidationError as exc:
            if "Kill switch" not in str(exc):
                raise
        else:
            raise AssertionError("Entry accepted after square-off")
        print("PASS scheduled cancellation, simulated exit, flat verification and entry lock")


if __name__ == "__main__":
    main()
