"""Synthetic rolling validation using the EMA grid example candles."""
from check_backtest_optimization import example


if __name__ == "__main__":
    bt = example()
    wf = bt.walk_forward(
        {"fast_ema": [3, 6], "slow_ema": [8, 12]},
        train_bars=40, test_bars=20, objective="net_pnl", quantity=10,
    )
    print(wf["folds"][["fold", "params", "train_score", "test_score", "closed_trades"]].to_string(index=False))
    print(wf["summary"])
    tested = wf["results"]
    if len(tested) != 3 or sum(len(result) for result in tested.values()) != 60:
        raise AssertionError("Expected three complete held-out windows")
    if sum(result.NET_PNL.iloc[-1] for result in tested.values()) != wf["summary"]["net_pnl"]:
        raise AssertionError("Fold results do not reconcile")
