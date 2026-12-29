from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from breezex import StrategyEngine, ValidationError


class LifecycleTests(TestCase):
    def setUp(self):
        self.bot = StrategyEngine()
        self.a = self.bot.create_strategy("Alpha", "NIFTY")
        self.b = self.bot.create_strategy("Beta", "BANKNIFTY")

    def test_named_cycle(self):
        bot = self.bot
        for revision, (action, status) in enumerate([
                (bot.start, "RUNNING"), (bot.pause, "PAUSED"), (bot.resume, "RUNNING"),
                (bot.stop, "STOPPED"), (bot.start, "RUNNING")], 2):
            expected = dict(name="Alpha", status=status, revision=revision)
            self.assertEqual(action(" alpha "), expected)
            self.assertEqual(action("Alpha"), expected)
            self.assertEqual(bot.run_once(lambda s: s.symbol),
                             {"Alpha": "NIFTY"} if status == "RUNNING" else {})
        self.assertEqual(bot.get_strategy_status("Beta")["revision"], 1)

    def test_bulk_controls(self):
        bot = self.bot
        bot.disable_strategy("Beta")
        self.assertEqual([s["name"] for s in bot.start()], ["Alpha"])
        self.assertEqual(bot.start(), [])
        bot.pause()
        bot.enable_strategy("Beta")
        bot.start()
        self.assertEqual(bot.get_strategy_status("Alpha")["status"], "PAUSED")
        self.assertEqual(bot.resume()[0]["name"], "Alpha")
        self.assertEqual(list(bot.run_once(lambda s: s)), ["Alpha", "Beta"])
        bot.pause("Alpha")
        self.assertEqual([s["name"] for s in bot.stop()], ["Alpha", "Beta"])
        self.assertEqual(bot.stop(), [])

    def test_invalid_transitions(self):
        bot = self.bot
        for method in [bot.pause, bot.resume, bot.stop]:
            with self.assertRaises(ValidationError):
                method("Alpha")
        bot.disable_strategy("Beta")
        for value in ["Beta", "unknown", None, " "]:
            with self.assertRaises(ValidationError):
                bot.start(value)
        bot.start("Alpha")
        bot.pause("Alpha")
        with self.assertRaises(ValidationError):
            bot.start("Alpha")
        bot.stop("Alpha")
        with self.assertRaises(ValidationError):
            bot.resume("Alpha")

    def test_guard_active_registration(self):
        bot = self.bot
        for action in (bot.start, bot.pause):
            snapshot = action("Alpha")
            for method in (bot.update_strategy, bot.unregister_strategy,
                           bot.disable_strategy, bot.enable_strategy):
                with self.assertRaises(ValidationError):
                    method("Alpha")
            self.assertEqual(bot.get_strategy_status("Alpha"), snapshot)
        bot.stop("Alpha")
        bot.update_strategy("Alpha", timeframe=10)
        self.assertEqual(bot.unregister_strategy("Alpha").config.timeframe, 10)

    def test_changed_entries_wait_for_next_cycle(self):
        bot = self.bot
        bot.start()
        def change(s):
            bot.stop("Beta")
            bot.unregister_strategy("Beta")
            bot.register_strategy(self.b)
            bot.start("Beta")
            bot.create_strategy("Gamma", "NIFTY")
            bot.start("Gamma")
            return s
        self.assertEqual(bot.run_once(change), {"Alpha": self.a})
        self.assertEqual(list(bot.run_once(lambda s: s)), ["Alpha", "Beta", "Gamma"])

    def test_concurrent_stop(self):
        bot = self.bot
        bot.start()
        entered, release = Event(), Event()
        def wait_for_stop(s):
            entered.set()
            self.assertTrue(release.wait(5))
            return s.symbol
        with ThreadPoolExecutor(1) as pool:
            task = pool.submit(bot.run_once, wait_for_stop)
            try:
                self.assertTrue(entered.wait(5))
                with self.assertRaises(ValidationError):
                    bot.run_once(lambda s: s)
                bot.stop()
            finally:
                release.set()
            self.assertEqual(task.result(), {"Alpha": "NIFTY"})
        self.assertEqual(bot.run_once(lambda s: s), {})

    def test_error_recovery(self):
        self.bot.start()
        with self.assertRaises(ValidationError):
            self.bot.run_once(None)
        with self.assertRaises(ValidationError):
            self.bot.run_once(lambda s: self.bot.run_once(print))
        with self.assertRaisesRegex(RuntimeError, "callback failed"):
            self.bot.run_once(lambda s: self.fail_callback())
        self.assertEqual(len(self.bot.run_once(lambda s: s)), 2)

    @staticmethod
    def fail_callback():
        raise RuntimeError("callback failed")

    def test_offline(self):
        with (patch("socket.socket.connect", side_effect=AssertionError("network")),
              patch("breezex.config.resolve", side_effect=AssertionError("credentials"))):
            self.bot.start()
            self.bot.pause()
            self.bot.resume()
            self.bot.run_once(lambda s: s.name)
            self.bot.stop()
        self.assertEqual(StrategyEngine().start(), [])
