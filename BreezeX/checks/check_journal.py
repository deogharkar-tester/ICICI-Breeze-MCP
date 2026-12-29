"""Offline execution journal and gross performance check."""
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
                           order_type="LIMIT", price=100, paper_price=100)
        client.exit_position("RELIANCE", quantity=2, price=102, paper_price=102)
        client.exit_position("RELIANCE", price=99, paper_price=99)
        report = client.get_trade_report()
        print(report[["tradingsymbol", "event", "closed_quantity", "net_quantity", "realized_pnl"]].to_string(index=False))
        summary = client.get_performance_summary(charges="0.25")
        if (summary["realized_pnl"], summary["win_rate_pct"], summary["max_drawdown"],
                summary["net_realized_pnl"]) != (1, 50, 3, 0.75):
            raise AssertionError("Unexpected journal totals")
        print("PASS 2 closing executions, 50% win rate, INR 1 gross and INR 0.75 net")


if __name__ == "__main__":
    main()
