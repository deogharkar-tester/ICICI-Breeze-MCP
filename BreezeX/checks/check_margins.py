"""Offline margin check using a synthetic NSE/NFO master."""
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
        cash = client.get_available_margin("NFO", mode="PAPER", paper_margin={
            "amount_allocated": 50000, "block_by_trade": 12500})
        premium = client.get_margin_required("NIFTY 29 DEC 2026 25000 CALL", exchange="NFO",
                                             transaction_type="BUY", quantity=65, price=100, mode="PAPER")
        if (cash, premium) != (37500, 6500):
            raise AssertionError("Incorrect simulated margin amounts")
        print("PASS simulated unblocked cash INR 37500 and option premium INR 6500")


if __name__ == "__main__":
    main()
