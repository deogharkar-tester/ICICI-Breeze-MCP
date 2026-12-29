"""Offline strategy reservation and persistence check."""
from pathlib import Path
from tempfile import TemporaryDirectory

from breezex import BreezeX, ValidationError


def main():
    with TemporaryDirectory() as root:
        options = dict(api_key="a", api_secret="b", session_token="c", auto_refresh=False,
                       instrument_dir=root, capital_db=Path(root) / "capital.sqlite3")
        client = BreezeX(**options)
        client.allocate_capital("breakout", 40000, total_capital=100000)
        client.allocate_capital("swing", 25000)
        try:
            client.allocate_capital("third", 35001)
        except ValidationError:
            pass
        else:
            raise AssertionError("Over-allocation accepted")
        restored = BreezeX(**options)
        if (restored.get_used_capital(), restored.get_available_capital()) != (65000, 35000):
            raise AssertionError("Incorrect restored balances")
        if restored.allocate_capital("swing", 0) != 60000:
            raise AssertionError("Incorrect release")
        print("PASS reserved INR 65000, available INR 35000, restored and released INR 25000")


if __name__ == "__main__":
    main()
