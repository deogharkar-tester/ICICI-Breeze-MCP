"""Offline P&L check with synthetic fills and prices."""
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
    with (TemporaryDirectory() as root,
          patch("breezex.instrument_master._download", side_effect=fixture),
          patch("breezex.trading_calendar._now", return_value=datetime(2026, 12, 28, 10, tzinfo=IST)),
          patch("breezex.api.fetch", side_effect=AssertionError("Unexpected broker request")),
          patch("socket.socket.connect", side_effect=AssertionError("Unexpected connection"))):
        client = BreezeX(api_key="a", api_secret="b", session_token="c", instrument_dir=root)
        client.place_order("RELIANCE", exchange="NSE", transaction_type="BUY",
                           quantity=5, price=100, order_type="LIMIT", paper_price=100)
        marks = {"RELIANCE": 102}
        if client.get_position_pnl("RELIANCE", prices=marks) != 10:
            raise AssertionError("Incorrect gross position P&L")
        client.exit_position("RELIANCE", quantity=2, price=102, paper_price=102)
        if client.get_live_pnl(prices=marks) != 6:
            raise AssertionError("Incorrect remaining open P&L")
        print("PASS open P&L INR 10 before partial exit and INR 6 after")


if __name__ == "__main__":
    main()
