"""Bounded, ordered execution of independent simulation jobs."""
from collections import deque
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import asdict
from decimal import getcontext, localcontext
from multiprocessing import get_context
from pickle import PicklingError, dumps

from ..exceptions import ValidationError


def _snapshot(engine):
    # Only simulation inputs cross the process boundary. Locks and caches stay local.
    if engine._strategy is not None and engine._strategy.callback is not None:
        try:
            dumps(engine._strategy.callback)
        except (AttributeError, TypeError, PicklingError) as exc:
            raise ValidationError("Process workers need a picklable strategy. Use a module-level function or threads.") from exc
    return (asdict(engine._config), engine._data, engine._strategy, engine._contract,
            engine._exits, engine._sizing, engine._schedules, engine._session_rules)


def _worker(context, function, engine, args):
    with localcontext(context):
        if isinstance(engine, tuple):
            from .engine import BacktestEngine
            trial = BacktestEngine(**engine[0])
            (trial._data, trial._strategy, trial._contract, trial._exits,
             trial._sizing, trial._schedules, trial._session_rules) = engine[1:]
            engine = trial
        return function(engine, *args)


def ordered_jobs(function, jobs, workers, backend):
    """Keep at most one submitted job per worker and yield in input order."""
    if type(workers) is not int or workers < 1 or backend not in ("thread", "process"):
        raise ValidationError("Use a positive integer workers and backend='thread' or 'process'.")
    if workers == 1:
        for key, trial, args in jobs:
            yield key, trial, function(trial, *args)
        return
    executor = (ProcessPoolExecutor(workers, mp_context=get_context("spawn"))
                if backend == "process" else ThreadPoolExecutor(workers))
    pending = deque()
    with executor:
        try:
            for key, trial, args in jobs:
                source = _snapshot(trial) if backend == "process" else trial
                future = executor.submit(_worker, getcontext().copy(), function, source, args)
                pending.append((key, trial, future))
                if len(pending) == workers:
                    name, engine, task = pending.popleft()
                    yield name, engine, task.result()
            for key, trial, task in pending:
                yield key, trial, task.result()
        finally:
            for _, _, task in pending:
                task.cancel()
