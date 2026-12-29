from decimal import localcontext
from threading import Barrier, get_ident
from unittest import TestCase

import pandas as pd

from breezex import BacktestEngine, ValidationError
from .test_backtest_optimization import engine
from .test_backtest_walk_forward import engine as walk_engine, run
from .test_backtest_multileg import legs
from .test_backtest_portfolio import member


class ParallelTests(TestCase):
    def check_search(self, bt, grid, backend="thread", **options):
        baseline = bt.grid_search(grid, **options)
        actual = bt.optimize_strategy(grid, workers=2, backend=backend, **options)
        pd.testing.assert_frame_equal(actual["trials"], baseline["trials"])
        self.assertEqual(actual["best_params"], baseline["best_params"])
        self.assertEqual(actual["best_metrics"], baseline["best_metrics"])
        if baseline["best_result"] is not None:
            pd.testing.assert_frame_equal(actual["best_result"], baseline["best_result"])
            self.assertEqual(actual["best_result"].attrs, baseline["best_result"].attrs)

    def test_thread_grid(self):
        self.check_search(engine(), {"level": [101, 102, 99, 100]}, constraint=lambda p: p["level"] != 102)

    def test_process_grid(self):
        self.check_search(engine(), {"level": [99, 100, 101]}, "process")

    def test_ties(self):
        self.check_search(engine(), {"level": [101, 102, 103]}, min_trades=0)

    def test_no_winner(self):
        self.check_search(engine(), {"level": [101, 102]}, constraint=lambda p: False)

    def test_basket(self):
        self.check_search(engine(), {"level": [9, 12]}, multileg=dict(
            legs=legs(), symbol="DEMO", expiry="2026-01-27", lot_size=25))

    def test_walk_forward(self):
        bt = walk_engine()
        expected = run(bt)
        actual = run(bt, workers=2)
        pd.testing.assert_frame_equal(actual["folds"], expected["folds"])
        for k, frame in expected["results"].items():
            pd.testing.assert_frame_equal(frame, actual["results"][k])
            self.assertEqual(frame.attrs, actual["results"][k].attrs)

    def test_portfolio(self):
        bt = BacktestEngine()
        strategies = dict(a=member([99, 100, 110, 108]), b=member([99, 100, 90, 92]))
        expected = bt.run_portfolio_backtest(strategies)
        for backend in ("process", "thread"):
            actual = bt.run_portfolio_backtest(strategies, workers=2, backend=backend)
            for table in ("result", "comparison", "correlation"):
                pd.testing.assert_frame_equal(actual[table], expected[table])
            self.assertEqual(actual["result"].attrs, expected["result"].attrs)

    def test_thread_overlap(self):
        bt = engine()
        barrier = Barrier(2, timeout=5)
        ids = set()
        def callback(history, level):
            if len(history) == 1:
                ids.add(get_ident())
                barrier.wait()
            return "HOLD"
        bt.register_strategy("parallel", callback, level=1)
        bt.grid_search({"level": [1, 2]}, workers=2)
        self.assertEqual(len(ids), 2)

    def test_worker_error(self):
        bt = engine()
        def broken(history, level):
            raise RuntimeError("simulation failure")
        bt.register_strategy("broken", broken, level=0)
        with self.assertRaisesRegex(RuntimeError, "simulation failure"):
            bt.grid_search({"level": [1, 2, 3]}, workers=2)
        with self.assertRaisesRegex(ValidationError, "picklable"):
            bt.grid_search({"level": [1, 2]}, workers=2, backend="process")

    def test_decimal_context(self):
        with localcontext() as ctx:
            ctx.prec = 18
            self.check_search(engine(), {"level": [99, 100]})

    def test_validation(self):
        for options in [dict(workers=0), dict(workers=True), dict(workers=1.2), dict(backend="unknown")]:
            with self.assertRaises(ValidationError):
                engine().grid_search({"level": [99]}, **options)

    def test_metrics_and_clock(self):
        bt = engine()
        replay = bt.replay_candles(execute_orders=True)
        replay.step()
        replay.reset()
        self.assertIsNone(replay.current_time)
        self.assertIsNone(replay.session_date)
        result = bt.run_backtest(execute_orders=True)
        self.assertEqual(bt.get_performance_metrics(result), bt.get_backtest_report(result)["summary"])
