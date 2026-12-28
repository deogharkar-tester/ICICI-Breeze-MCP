"""Run with python examples/example.py from BreezeX."""
from breezex import BreezeX

if __name__ == "__main__":
    tsl = BreezeX()
    print(tsl.get_ltp_data(names=["NIFTY", "ICICIBANK"]))
    print(tsl.get_historical_data("NIFTY", "INDEX", "60").tail())
