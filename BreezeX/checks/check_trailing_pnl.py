"""Offline stepped portfolio profit protection."""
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
          patch("breezex.api.fetch", side_effect=AssertionError("Unexpected request")),
          patch("socket.socket.connect", side_effect=AssertionError("Unexpected connection"))):
        client = BreezeX(api_key="a", api_secret="b", session_token="c", instrument_dir=root)
        client.set_trailing_pnl(activate_at=3000, lock_profit=1500, trail_by=500)
        args = dict(exchange="NSE", transaction_type="BUY", order_type="LIMIT", price=100, paper_price=100)
        client.place_order("RELIANCE", quantity=100, **args)
        for price, floor, blocked in [(129, None, False), (130, 1500, False), (135, 2000, False),
                                      (134, 2000, False), (120, 2000, True)]:
            with patch.object(client, "get_cached_ltp_data", return_value={"RELIANCE": price}):
                status = client.check_trailing_pnl()
            if status["trailing"]["floor"] != floor or status["blocked"] != blocked:
                raise AssertionError("Unexpected trailing state")
            print("Gross P&L", status["pnl"], "floor", floor, "blocked", blocked)
        try:
            client.place_order("RELIANCE", quantity=1, **args)
        except ValidationError as exc:
            if "Trailing" not in str(exc):
                raise
        else:
            raise AssertionError("Entry accepted after retracement")
        client.exit_position("RELIANCE", price=120, paper_price=120)
        print("PASS trailing lock and dedicated exit")


if __name__ == "__main__":
    main()
