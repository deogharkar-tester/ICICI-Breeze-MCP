"""Offline daily profit lock and safe exit demonstration."""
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
        client.set_max_profit(10)
        args = dict(exchange="NSE", transaction_type="BUY", order_type="LIMIT", price=100, paper_price=100)
        client.place_order("RELIANCE", quantity=5, **args)
        with patch.object(client, "get_cached_ltp_data", return_value={"RELIANCE": 102}):
            status = client.check_max_profit()
        if not status["blocked"] or status["pnl"] != 10:
            raise AssertionError("Expected exact threshold lock")
        try:
            client.place_order("RELIANCE", quantity=1, **args)
        except ValidationError as exc:
            if "Daily maximum profit" not in str(exc):
                raise
        else:
            raise AssertionError("Entry accepted after lock")
        client.exit_position("RELIANCE", price=102, paper_price=102)
        if client.get_net_quantity("RELIANCE") or not client.check_max_profit()["blocked"]:
            raise AssertionError("Exit or daily lock failed")
        print("PASS INR 10 profit target blocked entry, allowed exit and retained lock")


if __name__ == "__main__":
    main()
