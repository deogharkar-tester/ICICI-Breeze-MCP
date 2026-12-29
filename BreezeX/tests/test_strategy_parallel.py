from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from unittest import TestCase
from unittest.mock import Mock, patch

from breezex import StrategyEngine, ValidationError
from breezex import trading_calendar as cal
from checks.check_strategy_fno import market
from .test_strategy_live_signals import candles


class MultiStrategyTests(TestCase):
    def setUp(self):
        self.now = cal._local("2026-01-27T09:17:05")
        self.enterContext(patch.object(cal, "_now", return_value=self.now))
        self.bot = StrategyEngine(timeframe=1)
        for name in ("A", "B"):
            self.bot.create_strategy(name, name)
            self.bot.set_signal_rules(name, entry=("close", ">", 100))
        self.client = Mock()
        self.client.get_live_freshness.side_effect = lambda symbols, **kw: {symbols[0]: {"is_fresh": True}}
        self.client.get_live_candles.side_effect = lambda *a, **kw: candles([100, 101])
        self.bot.start()

    def cycle(self, callback=lambda e: e["signal"], **kw):
        return self.bot.run_multi_strategy_cycle(self.client, callback, **kw)

    def test_reads_and_callbacks_overlap(self):
        barrier = Barrier(2, timeout=3)
        def read(*args, **kw):
            barrier.wait()
            return candles([100, 101])
        def handler(event):
            barrier.wait()
            return event["name"]
        self.client.get_live_candles.side_effect = read
        report = self.cycle(handler, workers=2)
        self.assertEqual(list(report), ["A", "B"])
        self.assertEqual([r["result"] for r in report.values()], ["A", "B"])
        self.assertTrue(all(r["status"] == "SKIPPED" for r in self.cycle().values()))

    def test_error_isolation_and_claim(self):
        def handler(event):
            if event["name"] == "A":
                raise RuntimeError("bad callback")
        results = self.cycle(handler)
        self.assertEqual(results["A"]["error"], "RuntimeError: bad callback")
        self.assertEqual(results["B"], {"status": "DISPATCHED", "result": None})
        self.assertEqual(self.cycle()["A"]["status"], "SKIPPED")

    def test_data_error_retries(self):
        def read(symbol, *args, **kw):
            if symbol == "B":
                raise ValueError("unavailable")
            return candles([100, 101])
        self.client.get_live_candles.side_effect = read
        report = self.cycle()
        self.assertEqual(report["B"]["status"], "ERROR")
        self.assertEqual(report["A"]["result"], "BUY")
        self.client.get_live_candles.side_effect = lambda *a, **kw: candles([100, 101])
        self.assertEqual(self.cycle()["B"]["result"], "BUY")

    def test_replaced_registration_skips_queued_work(self):
        def handler(event):
            self.bot.stop("B")
            self.bot.start("B")
        report = self.cycle(handler, workers=1)
        self.assertEqual(report["B"]["status"], "SKIPPED")
        self.assertEqual(self.cycle()["B"]["status"], "DISPATCHED")

    def test_signal_guards(self):
        self.bot.stop()
        self.bot.set_signal_confirmation("A", observations=2)
        self.bot.schedule_strategy("B", times="10:00")
        self.bot.start()
        self.assertEqual([row["status"] for row in self.cycle().values()], ["SKIPPED", "SKIPPED"])
        self.cycle()
        self.assertEqual(self.bot.get_signal_confirmation("A")["count"], 1)

    def test_stop_skips_queue(self):
        def stop(event):
            self.bot.stop_scheduler()
        result = self.cycle(stop, workers=1)
        self.assertEqual(result["B"]["status"], "SKIPPED")
        self.assertEqual(self.bot.run_signal_cycle(self.client, lambda e: e["name"]), {"B": "B"})

    def test_no_reentry_during_worker(self):
        def handler(event):
            with self.assertRaises(ValidationError):
                self.bot.run_once(print)
            with self.assertRaises(ValidationError):
                self.cycle()
            return True
        self.assertTrue(all(r["result"] for r in self.cycle(handler).values()))

    def test_loop_slow_callback_does_not_block_other_strategy(self):
        entered, release, progressed = Event(), Event(), Event()
        calls = []
        def read(symbol, *args, **kw):
            if symbol == "B" and entered.is_set():
                progressed.set()
            return candles([100, 101])
        def handler(event):
            if event["name"] == "A":
                calls.append("A")
                entered.set()
                release.wait(4)
        self.client.get_live_candles.side_effect = read
        self.client.get_live_freshness.side_effect = lambda names, **kw: {names[0]: {"is_fresh": True}}
        # Introduce B after A is already occupied.
        self.bot.pause("B")
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(self.bot.run_multi_strategy_loop, self.client, handler,
                                 workers=2, poll_seconds=.01)
            try:
                self.assertTrue(entered.wait(3))
                self.bot.resume("B")
                self.assertTrue(progressed.wait(3))
                self.assertTrue(self.bot.get_multi_strategy_status()["strategies"]["A"]["busy"])
            finally:
                self.bot.stop_scheduler()
                release.set()
            report = future.result(timeout=3)
        self.assertFalse(report["running"])
        self.assertEqual(calls, ["A"])

    def test_loop_error_and_cleanup(self):
        def handler(event):
            if event["name"] == "A":
                raise LookupError("failed")
            self.bot.stop_scheduler()
        report = self.bot.run_multi_strategy_loop(self.client, handler, workers=1, poll_seconds=.01)
        self.assertEqual(report["strategies"]["A"]["last_error"], "LookupError: failed")
        self.assertEqual(report["strategies"]["B"]["dispatched"], 1)
        self.assertEqual(self.bot.run_signal_cycle(self.client, print), {})

    def test_worker_count_and_stop_during_read(self):
        entered, release = Event(), Event()
        def read(*args, **kw):
            entered.set()
            release.wait(3)
            return candles([100, 101])
        self.client.get_live_candles.side_effect = read
        callback = Mock()
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(self.cycle, callback, workers=1)
            try:
                self.assertTrue(entered.wait(2))
                status = self.bot.get_multi_strategy_status()
                self.assertTrue(status["running"])
                self.assertFalse(status["strategies"]["B"]["busy"])
                self.bot.stop_scheduler()
            finally:
                release.set()
            results = future.result(timeout=3)
        callback.assert_not_called()
        self.assertTrue(all(r["status"] == "SKIPPED" for r in results.values()))
        self.assertFalse(self.bot.get_multi_strategy_status()["running"])

    def test_invalid_arguments(self):
        for workers in (0, -1, True, 1.5):
            with self.assertRaises(ValidationError):
                self.cycle(workers=workers)
        with self.assertRaises(ValidationError):
            self.bot.run_multi_strategy_loop(self.client, print, poll_seconds=0)
        with self.assertRaises(ValidationError):
            self.cycle(None)
        self.bot.pause()
        self.assertEqual(self.cycle(), {})

    def test_shared_paper_trade_limit(self):
        with market() as (bot, client, prices, poll):
            bot.set_fno_execution("trend", client, product="CALL")
            name = bot.preview_fno_contract("trend", spot_price=25000)["symbol"]
            bot.create_strategy("stock", "RELIANCE")
            bot.set_signal_rules("stock", entry=("close", ">", 100))
            bot.set_auto_execution("stock", client, quantity=2)
            client.set_trade_limits(1, mode="PAPER")
            client.get_live_freshness.return_value["RELIANCE"] = {"is_fresh": True}
            prices.update({name: 101, "RELIANCE": 102})
            poll(0, 25000)
            bot.start()
            with self.assertRaises(ValidationError):
                bot.run_multi_strategy_cycle(Mock(), print)
            results = bot.run_multi_strategy_cycle(client, lambda e: e["execution"]["status"])
            self.assertCountEqual([row["result"] for row in results.values()], ["FILLED", "BLOCKED"])
            self.assertEqual(len(client._stream.ticks.paper.open_costs), 1)
