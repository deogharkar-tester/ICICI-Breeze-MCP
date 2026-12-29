"""Offline paper position lifecycle with synthetic instruments and prices."""
from datetime import datetime
from tempfile import TemporaryDirectory
from unittest.mock import patch

from breezex import BreezeX
from breezex.trading_calendar import IST

if __package__:
    from ._fixtures import fixture
else:
    from _fixtures import fixture


def main():
    fixed = datetime(2026, 12, 28, 10, tzinfo=IST)
    with (TemporaryDirectory() as root,
          patch("breezex.instrument_master._download", side_effect=fixture),
          patch("breezex.trading_calendar._now", return_value=fixed),
          patch("breezex.api.fetch", side_effect=AssertionError("Unexpected broker call")),
          patch("socket.socket.connect", side_effect=AssertionError("Unexpected connection"))):
        client = BreezeX(api_key="test", api_secret="test", session_token="test", instrument_dir=root)
        client.place_order("RELIANCE", exchange="NSE", transaction_type="BUY",
                           quantity=5, order_type="LIMIT", price=100, paper_price=100)
        client.exit_position("RELIANCE", quantity=2, price=100, paper_price=100)
        if client.get_net_quantity("RELIANCE") != 3:
            raise AssertionError("Incorrect quantity after partial exit")
        print(client.get_open_positions().to_string(index=False))
        client.exit_position("RELIANCE", price=100, paper_price=100)
        if not client.get_open_positions().empty or client.get_positions(mode="PAPER").side.tolist() != ["FLAT"]:
            raise AssertionError("Full exit did not flatten the position")
        print("PASS paper entry, partial exit and full exit")


if __name__ == "__main__":
    main()
