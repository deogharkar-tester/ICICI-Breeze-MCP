"""Compare three synthetic contracts offline."""
import pandas as pd

from breezex import BacktestEngine


def main():
    bars = pd.DataFrame(dict(timestamp=pd.date_range("2026-01-27 15:27", periods=3, freq="min"),
                             open=[11, 10, 8], high=[12, 12, 9], low=[10, 9, 6], close=[11, 10, 7]))
    for kind, side in [("FUT", "LONG"), ("CE", "LONG"), ("PE", "SHORT")]:
        bt = BacktestEngine(mode="POSITIONAL")
        bt.prepare_derivative_data(
            bars, symbol="DEMO", instrument=kind, expiry="2026-01-27", lot_size=25,
            strike=None if kind == "FUT" else 100, direction=side,
            margin_per_lot=500 if kind != "CE" else None,
        )
        bt.set_position_sizing(lots=2)
        bt.set_entry_conditions(("close", "==", 11))
        result = bt.run_backtest(execute_orders=True)
        pnl = result.NET_PNL.iloc[-1]
        print(kind, side, result.EXIT_REASON.iloc[-1], pnl)
        if pnl != (150 if side == "SHORT" else -150) or result.EXIT_REASON.iloc[-1] != "EXPIRY":
            raise AssertionError("Unexpected expiry fill")


if __name__ == "__main__":
    main()
