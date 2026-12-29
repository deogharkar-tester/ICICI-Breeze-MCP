"""Create an offline chart from synthetic daily candles without broker access."""
from datetime import date, timedelta
from math import cos, sin
from pathlib import Path
import sys
from tempfile import mkdtemp

import pandas as pd

from breezex import BacktestEngine
from breezex.trading_calendar import cache_day


def example():
    days = [date(2025, 9, 1) + timedelta(days=i) for i in range(105)]
    dates = [day for day in days if cache_day(day)]
    prices = [round(200 + i * .48 + 6 * sin(i / 3) + 2 * cos(i * 1.7), 2)
              for i in range(len(dates))]
    opens = [prices[0], *prices[:-1]]
    bars = pd.DataFrame(dict(timestamp=pd.to_datetime(dates), open=opens, close=prices,
                             high=list(map(max, opens, prices)), low=list(map(min, opens, prices)),
                             enter=[i % 18 == 0 for i in range(len(dates))],
                             leave=[i % 18 == 13 for i in range(len(dates))]))
    bt = BacktestEngine(mode="POSITIONAL", brokerage=10)
    bt.prepare_backtest_data(bars, timeframe="1day")
    bt.set_entry_conditions("enter")
    bt.set_exit_conditions("leave")
    bt.set_trading_session(settle_at_end=True)
    return bt, bt.run_backtest(execute_orders=True, quantity=350)


if __name__ == "__main__":
    bt, result = example()
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(mkdtemp()) / "backtest.html"
    bt.export_backtest_chart(result, path, title="Synthetic daily strategy")
    print(path.resolve().as_uri())
