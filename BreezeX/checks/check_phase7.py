"""Integrated offline capital, risk, execution, square-off and reporting check."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from breezex import BreezeX, ValidationError
from breezex.trading_calendar import IST

if __package__:
    from ._fixtures import fixture
else:
    from _fixtures import fixture


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def lifecycle(options, clock, timer):
    client = BreezeX(**options)
    require(client.get_trading_mode() == "PAPER", "Expected PAPER mode")
    funds = dict(mode="PAPER", paper_funds={"total_bank_balance": 50000, "unallocated_balance": 20000})
    require(client.get_balance(**funds) == 50000, "Bank balance")
    client.allocate_capital("demo", 10000, total_capital=client.get_available_funds(**funds))
    qty = client.calculate_quantity(client.get_used_capital("demo"), 1, 100, 90, tradingsymbol="RELIANCE")
    lots = client.calculate_lots(10000, 1, 100, 90, lot_size=65)
    require(qty == 10 and lots == 0, "Risk budget")
    args = dict(exchange="NSE", transaction_type="BUY", price=100, quantity=qty)
    required = client.get_margin_required("RELIANCE", mode="PAPER", **args)
    available = client.get_available_margin("NSE", mode="PAPER",
                                            paper_margin={"amount_allocated": 1200, "block_by_trade": 50})
    require(required == 1000 and available >= required, "Margin estimate")
    print("PASS funds, capital, sizing and margin")

    client.set_max_loss(50)
    client.set_max_profit(100)
    client.set_trailing_pnl(30, 15, 5)
    client.set_trade_limits(4, max_open_positions=1)
    client.place_order("RELIANCE", order_type="LIMIT", paper_price=100, **args)
    marks = {"RELIANCE": 104}
    require(client.get_net_quantity("RELIANCE") == qty, "Position quantity")
    require(client.get_holding_value(mode="PAPER", prices=marks) == 1040, "Holding value")
    with patch.object(client, "get_cached_ltp_data", return_value=marks):
        require(client.check_trailing_pnl()["trailing"]["floor"] == 25, "Activation")
        client.place_order("RELIANCE", exchange="NSE", transaction_type="BUY",
                           quantity=1, price=90, order_type="LIMIT", paper_price=104)
        client.cancel_all_orders()
        client.exit_position("RELIANCE", quantity=5, price=104, paper_price=104)
        require(client.get_realized_pnl() == client.get_live_pnl() == 20, "Split P&L")
        marks["RELIANCE"] = 101
        require(client.check_max_profit()["reason"] == "trailing", "Combined lock")
        try:
            client.place_order("RELIANCE", order_type="LIMIT", paper_price=101,
                               **(args | {"quantity": 2}))
        except ValidationError as error:
            require("Trailing" in str(error), "Wrong rejection")
        else:
            raise AssertionError("Entry bypassed trailing lock")
    print("PASS holdings, positions, partial exit, P&L and risk controls")

    clock.return_value = client.set_auto_squareoff("15:15", paper_prices=marks)
    timer.call_args.args[1]()
    report = client.get_squareoff_status()
    require(report["verified_flat"] and report["locked"], "Scheduled exit")
    require(client.check_trade_limits()["trades"] == 3, "Filled order count")
    require(client.get_unrealized_pnl() == 0, "Open P&L after exit")
    journal = client.get_trade_report()
    require(journal.event.tolist() == ["OPEN", "PARTIAL_EXIT", "CLOSE"], "Journal sequence")
    fees = client.calculate_charges(transaction_type="BUY", quantity=qty, price=100, brokerage=1,
                                    exchange_pct=0, sebi_pct=0, stt_pct=0, stamp_duty_pct=0, gst_pct=0)
    total_fees = fees["total_charges"] + 2  # Two synthetic exit fees of INR 1 each.
    summary = client.get_performance_summary(charges=total_fees)
    require(summary["realized_pnl"] == journal.realized_pnl.sum() == 25, "Gross reconciliation")
    require(summary["net_realized_pnl"] == client.get_net_pnl(charges=total_fees) == 22, "Net reconciliation")
    restored = BreezeX(**options)
    require(restored.get_squareoff_status()["locked"] and restored.check_max_loss()["blocked"],
            "Restart lost risk locks")
    require(restored.get_used_capital() == 10000 and restored.check_trade_limits()["max_trades"] == 4,
            "Restart lost configuration")
    require(restored.get_trade_report().empty, "Paper history leaked between clients")
    print("PASS scheduled exit, journal, gross INR 25 / net INR 22 and SQLite restart")


def main():
    with (TemporaryDirectory() as root,
          patch("breezex.instrument_master._download", side_effect=fixture),
          patch("breezex.trading_calendar._now", return_value=datetime(2026, 12, 28, 10, tzinfo=IST)) as clock,
          patch("breezex.squareoff.Timer") as timer,
          patch("breezex.api.fetch", side_effect=AssertionError("Broker request")) as read,
          patch("breezex.placement.HTTPSConnection", side_effect=AssertionError("Broker write")) as write,
          patch("socket.socket.connect", side_effect=AssertionError("Network connection")) as connect):
        lifecycle(dict(api_key="test", api_secret="test", session_token="test", instrument_dir=root,
                       capital_db=Path(root) / "portfolio.sqlite3"), clock, timer)
        for operation in (read, write, connect):
            operation.assert_not_called()
    print("PASS Phase 7 offline lifecycle")


if __name__ == "__main__":
    main()
