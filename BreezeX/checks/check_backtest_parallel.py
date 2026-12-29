"""Compare sequential, thread and spawned-process runs on the same synthetic grid."""
from time import perf_counter

import pandas as pd

from check_backtest_optimization import example


def main():
    bt = example()
    grid = dict(fast_ema=[3, 4, 5, 6], slow_ema=[8, 12, 18])
    baseline = None
    for workers, backend in [(1, "thread"), (2, "thread"), (2, "process")]:
        start = perf_counter()
        run = bt.grid_search(grid, quantity=10, workers=workers, backend=backend)
        elapsed = perf_counter() - start
        if baseline is None:
            baseline = run
        pd.testing.assert_frame_equal(run["trials"], baseline["trials"])
        pd.testing.assert_frame_equal(run["best_result"], baseline["best_result"])
        if run["best_result"].attrs != baseline["best_result"].attrs:
            raise AssertionError("Execution records differ")
        print(workers, backend, f"{elapsed:.3f}s", run["best_params"], run["best_score"])


if __name__ == "__main__":
    main()
