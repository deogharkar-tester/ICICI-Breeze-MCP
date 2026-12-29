"""Offline realized and unrealized P&L lifecycle."""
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
          patch("breezex.api.fetch", side_effect=AssertionError("Unexpected request")),
          patch("socket.socket.connect", side_effect=AssertionError("Unexpected connection"))):
        client = BreezeX(api_key="a", api_secret="b", session_token="c", instrument_dir=root)
        client.place_order("RELIANCE", exchange="NSE", transaction_type="BUY", quantity=5,
                           price=100, order_type="LIMIT", paper_price=100)
        client.exit_position("RELIANCE", quantity=2, price=102, paper_price=102)
        if (client.get_realized_pnl(), client.get_unrealized_pnl(prices={"RELIANCE": 102})) != (4, 6):
            raise AssertionError("Incorrect partial exit P&L")
        client.exit_position("RELIANCE", price=99, paper_price=99)
        if (client.get_realized_pnl(), client.get_unrealized_pnl()) != (1, 0):
            raise AssertionError("Incorrect full exit P&L")
        print("PASS partial exit INR 4 realized / 6 open, full exit INR 1 realized / 0 open")


if __name__ == "__main__":
    main()
