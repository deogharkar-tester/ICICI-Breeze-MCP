"""Offline risk sizing with a synthetic contract master."""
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
        args = dict(capital=100000, risk_percent=1, entry_price=100, stop_loss=95,
                    tradingsymbol="NIFTY 29 DEC 2026 25000 CALL")
        results = (client.calculate_quantity(100000, 1, 200, 180),
                   client.calculate_lots(**args), client.calculate_quantity(**args),
                   client.calculate_lots(**(args | {"capital": 10000})))
        if results != (50, 3, 195, 0):
            raise AssertionError("Unexpected position size")
        print("PASS 50 equity units, 3 simulated lots / 195 units, 0 lots for insufficient budget")


if __name__ == "__main__":
    main()
