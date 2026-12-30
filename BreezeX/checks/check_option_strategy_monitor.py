"""Replay two synthetic quote snapshots for one pinned ATM straddle."""
from unittest.mock import patch

from breezex import OptionStrategyEngine, trading_calendar

if __package__:
    from .check_strategy_fno import market
else:
    from check_strategy_fno import market


def ticks(symbols, prices):
    return {symbol: dict(ltp=price, last_trade_time=trading_calendar._now())
            for symbol, price in zip(symbols, prices, strict=True)}


def main():
    with market() as (_, client, _, _):
        plan = OptionStrategyEngine().straddle("NIFTY")
        monitor = plan.monitor_premium(client, spot_price=25000)
        frames = [ticks(monitor.symbols, values) for values in ((100, 80), (112, 75))]
        with patch.object(client._stream.ticks, "cached", side_effect=frames):
            reports = list(monitor.updates(interval_seconds=.01, samples=2))
        for report in reports:
            print(report["combined_premium"], report["synthetic_futures_price"], report["change"])
        if reports[-1]["change"]["synthetic_futures_price"] != 17:
            raise AssertionError("Unexpected synthetic price movement")


if __name__ == "__main__":
    main()
