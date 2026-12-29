"""Offline funds check using synthetic amounts and no broker login."""
from tempfile import TemporaryDirectory
from unittest.mock import patch

from breezex import BreezeX

FUNDS = {
    "total_bank_balance": 100000,
    "unallocated_balance": "20000.00",
    "allocated_equity": 30000,
    "block_by_trade_equity": 5000,
    "allocated_fno": 50000,
    "block_by_trade_fno": "12500.53",
}


def main():
    with (TemporaryDirectory() as root,
          patch("breezex.api.fetch", side_effect=AssertionError("Unexpected broker request")),
          patch("socket.socket.connect", side_effect=AssertionError("Unexpected connection"))):
        client = BreezeX(api_key="test", api_secret="test", session_token="test",
                         instrument_dir=root, auto_refresh=False)
        paper = dict(mode="PAPER", paper_funds=FUNDS)
        result = (client.get_balance(**paper), client.get_available_funds(**paper),
                  client.get_available_funds("NSE", **paper), client.get_available_funds("NFO", **paper))
        if result != (100000, 20000, 25000, 37499.47):
            raise AssertionError("Unexpected simulated funds")
        print("PASS paper balance, unallocated cash, NSE and NFO estimates (INR)", result)


if __name__ == "__main__":
    main()
