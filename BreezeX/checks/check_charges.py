"""Offline synthetic rates for arithmetic verification only."""
from tempfile import TemporaryDirectory

from breezex import BreezeX


def main():
    example = BreezeX.calculate_charges(
        transaction_type="BUY", quantity=100, price=100, brokerage=10,
        exchange_pct=0.02, sebi_pct=0.001, stt_pct=0, stamp_duty_pct=0.01, gst_pct=18)
    with TemporaryDirectory() as root:
        client = BreezeX(api_key="a", api_secret="b", session_token="c",
                         instrument_dir=root, auto_refresh=False)
        if example["total_charges"] != 15.28 or client.get_net_pnl(charges=example) != -15.28:
            raise AssertionError("Incorrect fees or net P&L")
    print("PASS synthetic charges INR 15.28 and net P&L after deduction")


if __name__ == "__main__":
    main()
