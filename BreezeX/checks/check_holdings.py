"""Offline validation of demat valuation using mock broker responses."""
from tempfile import TemporaryDirectory
from unittest.mock import patch

from breezex import BreezeX, api

if __package__:
    from ._fixtures import fixture
else:
    from _fixtures import fixture


def main():
    data = [{"stock_code": "RELIND", "quantity": "5", "demat_avail_quantity": "2"}]
    with (TemporaryDirectory() as root,
          patch("breezex.instrument_master._download", side_effect=fixture),
          patch.object(api, "holdings", return_value={"data": data}),
          patch.object(api, "fetch", side_effect=AssertionError("Unexpected broker request")),
          patch("socket.socket.connect", side_effect=AssertionError("Unexpected connection"))):
        client = BreezeX(api_key="a", api_secret="b", session_token="c", instrument_dir=root)
        print(client.get_holdings(mode="LIVE").to_string(index=False))
        value = client.get_holding_value("RELIANCE", prices={"RELIANCE": 100.25})
        if value != 501.25 or not client.get_holdings(mode="PAPER").empty:
            raise AssertionError("Incorrect valuation or account isolation")
        print("PASS simulated demat value INR 501.25 and separate paper holdings")


if __name__ == "__main__":
    main()
