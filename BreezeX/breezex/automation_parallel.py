"""Concurrent strategy polling with one outstanding task per registration."""
from concurrent.futures import ThreadPoolExecutor
from decimal import getcontext, localcontext
from threading import Event

from .exceptions import ValidationError


class MultiStrategyMixin:
    def run_multi_strategy_cycle(self, client, callback, *, workers=4):
        """Run one concurrent signal poll. Return per-strategy outcomes in registration order."""
        return self._run_multi(client, callback, workers, None)

    def run_multi_strategy_loop(self, client, callback, *, workers=4, poll_seconds=1):
        """Poll available strategies independently until stop_scheduler(). Return final counters."""
        if type(poll_seconds) not in (int, float) or not 0 < poll_seconds <= 60:
            raise ValidationError("Use a polling interval above zero and at most 60 seconds.")
        return self._run_multi(client, callback, workers, poll_seconds)

    def get_multi_strategy_status(self):
        """Inspect current or most recent concurrent run without waiting for worker callbacks."""
        with self._lock:
            return dict(running=self._multi_running,
                        strategies={name: stats.copy() for name, stats in self._multi_status.items()})

    def _multi_task(self, key, record, callback, client, stop, context):
        name = record.definition.name
        with self._lock:
            stats = self._multi_status[name]
            stats["busy"] = True
        try:
            with localcontext(context):
                item = self._dispatch_strategy(key, record, callback, market_only=True, at=None,
                                               scheduled=False, stop=stop, signals=True, signal_client=client)
            if item is None:
                outcome = dict(status="SKIPPED")
            else:
                outcome = dict(status="DISPATCHED", result=item[1])
        except Exception as exc:
            # A callback can fail after its paper order has filled. Never replay the claim.
            outcome = dict(status="ERROR", error=f"{type(exc).__name__}: {exc}")
        finally:
            with self._lock:
                stats["busy"] = False
        with self._lock:
            stats[outcome["status"].lower()] += 1
            if "error" in outcome:
                stats["last_error"] = outcome["error"]
        return outcome

    def _run_multi(self, client, callback, workers, poll_seconds):
        if type(workers) is not int or workers < 1:
            raise ValidationError("Use a positive integer worker count.")
        if client is None or not callable(callback):
            raise ValidationError("Supply a subscribed client and callable strategy handler.")
        stop = Event()
        with self._lock:
            if self._cycle_active or self._scheduler_stop is not None:
                raise ValidationError("A scheduler or strategy cycle is already in progress.")
            self._scheduler_stop = stop
            self._multi_running = True
            self._multi_status = {}
        jobs = {}
        try:
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="breezex-strategy") as pool:
                try:
                    while not stop.is_set():
                        for key, future in list(jobs.items()):
                            if future.done():
                                future.result()
                                del jobs[key]
                        with self._lock:
                            pending = [(key, r) for key, r in self._strategies.items()
                                       if r.status == "RUNNING" and r.rules is not None]
                            if any(r.execution and r.execution.client is not client for _, r in pending):
                                raise ValidationError("Use the client bound to automatic execution.")
                            for key, record in pending:
                                if key in jobs:
                                    continue
                                name = record.definition.name
                                self._multi_status.setdefault(name, dict(busy=False, dispatched=0, skipped=0,
                                                                         error=0, last_error=None))
                                jobs[key] = pool.submit(self._multi_task, key, record, callback, client,
                                                        stop, getcontext().copy())
                        if poll_seconds is None:
                            return {r.definition.name: jobs[key].result() for key, r in pending}
                        stop.wait(poll_seconds)
                finally:
                    stop.set()
            for future in jobs.values():
                future.result()
        finally:
            with self._lock:
                self._multi_running = False
                self._scheduler_stop = None
                summary = self.get_multi_strategy_status()
        return summary
