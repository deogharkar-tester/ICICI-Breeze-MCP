"""Offline trade and position cap demonstration."""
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
    with (TemporaryDirectory() as root,
          patch("breezex.instrument_master._download", side_effect=fixture),
          patch("breezex.trading_calendar._now", return_value=datetime(2026, 12, 28, 10, tzinfo=IST)),
          patch("breezex.api.fetch", side_effect=AssertionError("Unexpected broker request")),
          patch("socket.socket.connect", side_effect=AssertionError("Unexpected connection"))):
        client = BreezeX(api_key="a", api_secret="b", session_token="c", instrument_dir=root)
        client.set_trade_limits(max_trades=2, max_open_positions=1)
        args = dict(exchange="NSE", transaction_type="BUY", price=100, order_type="LIMIT", paper_price=100)
        client.place_order("RELIANCE", quantity=1, **args)
        for symbol, reason in [("NIFTY 29 DEC 2026 FUT", "Maximum open positions"), ("RELIANCE", "Maximum daily trades")]:
            try:
                if symbol == "RELIANCE":
                    client.place_order(symbol, quantity=3, **args)
                else:
                    client.place_order(symbol, quantity=65, **(args | {"exchange": "NFO"}))
            except ValidationError as exc:
                if reason not in str(exc):
                    raise
            else:
                raise AssertionError("Order limit bypassed")
            if symbol != "RELIANCE":
                client.place_order("RELIANCE", quantity=2, **args)
        client.exit_position("RELIANCE", price=100, paper_price=100)
        if client.check_trade_limits()["open_positions"]:
            raise AssertionError("Exit failed")
        print("PASS position cap, trade cap and dedicated exit")


if __name__ == "__main__":
    main()
