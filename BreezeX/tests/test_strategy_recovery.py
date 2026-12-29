from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from breezex import StrategyEngine, ValidationError
from breezex import trading_calendar as cal
from checks.check_strategy_execution import simulation
from checks.check_strategy_fno import market
from checks.check_strategy_modes import broker
from checks.check_strategy_recovery import fresh_client
from .test_strategy_live_signals import candles


class RecoveryTests(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "strategy.sqlite"

    def restore(self, client=None):
        return StrategyEngine.restore_state(self.path, client=client)

    def test_defaults_rules_schedule_and_watchlist(self):
        b = StrategyEngine(timeframe=1)
        b.save_state(self.path)
        b.configure_strategy(max_age_seconds=30)
        b.create_strategy("Test", "NIFTY", exchange="INDEX")
        b.set_signal_rules("test", timeframes={5: {"sma": [2]}}, entry=("close", ">", "TF5_SMA_2"))
        b.schedule_strategy("test", times=["09:20", "10:30"])
        b.create_watchlist("Main", ["A", "B"])
        b.create_strategy("off", "SBIN")
        b.disable_strategy("off")
        b.start()
        recovered = self.restore()
        self.assertEqual(recovered.get_strategy("Test"), b.get_strategy("test"))
        self.assertEqual(recovered.get_strategy_schedule("test"), b.get_strategy_schedule("Test"))
        self.assertEqual(recovered.get_signal_rules("test"), b.get_signal_rules("Test"))
        self.assertEqual(recovered.get_watchlist("main"), ("A", "B"))
        self.assertEqual(recovered.get_strategy_status("off")["status"], "DISABLED")
        self.assertEqual(recovered.get_strategy_status("test")["status"], "STOPPED")
        self.assertEqual(recovered.reset_strategy_config()["max_age_seconds"], 60)

    def test_callback_failure_cannot_replay(self):
        with simulation() as (b, c, step):
            b.set_reentry_rules("trend", max_trades=1)
            b.save_state(self.path)
            b.start()
            with self.assertRaises(RuntimeError):
                step(0, 101, Mock(side_effect=RuntimeError))
            fresh = fresh_client(c)
            recovered = self.restore(fresh)
            self.assertEqual(recovered.get_reentry_status("trend")["trades_today"], 1)
            self.assertEqual(fresh.get_net_quantity("RELIANCE", mode="PAPER"), 2)
            recovered.start()
            self.assertFalse(recovered.run_signal_cycle(fresh, print))
            self.assertEqual(len(fresh._stream.ticks.paper.orders), 1)

    def test_strategy_confirmation_duplicate_tick(self):
        b = StrategyEngine(timeframe=1, trigger="TICK")
        b.create_strategy("fast", "NIFTY")
        b.set_signal_rules("fast", entry=("close", ">", 100))
        b.set_signal_confirmation("fast")
        b.save_state(self.path)
        b.start()
        c = Mock()
        c.get_live_freshness.return_value = {"NIFTY": {"is_fresh": True}}
        now = cal._local("2026-01-27T09:17:05")
        def cycle(engine, price):
            bars = candles([100, 101, price])
            bars.loc[2, "is_closed"] = False
            c.get_live_candles.return_value = bars
            c.get_cached_tick.return_value = dict(ltp=price, last_trade_time=now)
            return engine.run_signal_cycle(c, lambda e: e["signal"])
        with patch.object(cal, "_now", return_value=now):
            self.assertFalse(cycle(b, 102))
            r = self.restore()
            r.start()
            self.assertFalse(cycle(r, 102))
            self.assertEqual(cycle(r, 103), {"fast": "BUY"})

    def test_slot_saved_before_callback(self):
        b = StrategyEngine()
        b.create_strategy("a", "SBIN")
        b.schedule_strategy("a", interval_minutes=1)
        b.save_state(self.path)
        b.start()
        at = "2026-01-27T09:30"
        with self.assertRaises(RuntimeError):
            b.run_pending(Mock(side_effect=RuntimeError), at=at)
        r = self.restore()
        r.start()
        self.assertEqual(r.run_pending(print, at=at), {})

    def test_risk_and_capital(self):
        with simulation() as (b, c, step):
            c.allocate_capital("trend", 10000, total_capital=20000)
            b.set_strategy_risk("trend", max_loss=10, exit_on_breach=True)
            b.set_portfolio_risk(c, max_positions=2)
            b.save_state(self.path)
            b.start()
            step(0, 105)
            step(1, 99)
            fresh = fresh_client(c)
            r = self.restore(fresh)
            self.assertEqual(r.get_risk_status("trend")["breach"], "MAX_LOSS")
            self.assertEqual(r.get_risk_status()["gross_pnl"], -12)
            self.assertEqual(fresh.get_used_capital("trend"), 10000)

    def test_basket_and_protection(self):
        with market() as (b, c, prices, poll):
            b.set_multileg_execution("trend", c, legs={
                "lower":dict(instrument="CE", direction="LONG"),
                "upper":dict(instrument="CE", strike="OTM", direction="SHORT")})
            b.set_auto_protection("trend", target=300)
            legs = b.preview_multileg_contracts("trend", spot_price=25000)
            low, high = [p["contract"]["symbol"] for p in legs.values()]
            prices.update({low: 100, high: 70})
            b.save_state(self.path)
            b.start()
            poll(0, 25000)
            fresh = fresh_client(c)
            r = self.restore(fresh)
            self.assertEqual(r.get_auto_execution("trend"), b.get_auto_execution("trend"))
            prices[low] = 105
            r.start()
            with patch.object(fresh, "get_cached_tick", side_effect=c.get_cached_tick.side_effect):
                result = r.run_signal_cycle(fresh, lambda e: e["reason"])
            self.assertEqual(result, {"trend": "TARGET"})
            self.assertFalse(fresh._stream.ticks.paper.open_costs)

    def test_paper_requires_empty_client(self):
        with simulation() as (b, c, step):
            b.save_state(self.path)
            b.start()
            step(0, 104)
            with self.assertRaises(ValidationError):
                self.restore()
            with self.assertRaises(ValidationError):
                self.restore(c)
            r = self.restore(fresh_client(c))
            self.assertEqual(r.get_strategy_status("trend")["status"], "STOPPED")

    def test_live_acknowledgement_disarmed(self):
        with broker() as (b, c, step, state):
            b.save_state(self.path)
            b.start()
            step(0, 101)
            r = self.restore()
            self.assertEqual(len(state.calls), 1)
            self.assertEqual(r.get_recovery_status()["live"]["trend"]["pending_order_id"], "1")
            self.assertIsNone(r.get_auto_execution("trend"))
            self.assertEqual(r.get_strategy("trend").config.mode, "PAPER")
            with self.assertRaises(ValidationError):
                r.start()
            with self.assertRaises(ValidationError):
                r.acknowledge_live_recovery("trend")
            with self.assertRaises(ValidationError):
                r.set_auto_execution("trend", c, mode="LIVE", quantity=1, confirm_live=True)
            r.acknowledge_live_recovery("trend", reconciled=True)
            self.assertFalse(self.restore().get_recovery_status()["live"])

    def test_crash_inside_live_write(self):
        with broker() as (b, c, step, state):
            b.save_state(self.path)
            b.start()
            with patch("breezex.placement.submit", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                step(0, 101)
            self.assertTrue(b.get_recovery_status()["failed"])
            with self.assertRaises(ValidationError):
                b.save_state()
            recovery = self.restore().get_recovery_status()["live"]["trend"]
            self.assertEqual(recovery["intent"]["side"], "BUY")
            self.assertEqual(recovery["intent"]["quantity"], 2)

    def test_stale_writer_no_live_write(self):
        with broker() as (b, c, step, state):
            b.save_state(self.path)
            b.start()
            self.restore()
            with self.assertRaises(ValidationError):
                step(0, 101)
            self.assertFalse(state.calls)
            self.assertTrue(b.get_recovery_status()["failed"])

    def test_fresh_path_and_bad_database(self):
        b = StrategyEngine()
        b.save_state(self.path)
        with self.assertRaises(ValidationError):
            StrategyEngine().save_state(self.path)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE strategy_checkpoint SET format=999")
        with self.assertRaises(ValidationError):
            self.restore()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE strategy_checkpoint SET format=1, payload='invalid'")
        with self.assertRaises(ValidationError):
            self.restore()

    def test_no_client_secrets(self):
        with simulation() as (b, c, step):
            c._session.values = ("UNIQUE_KEY_123", "UNIQUE_SECRET_123", "UNIQUE_TOKEN_123")
            b.save_state(self.path)
            self.assertNotIn(b"UNIQUE_", self.path.read_bytes())

    def test_interrupted_transaction(self):
        b = StrategyEngine()
        b.create_strategy("old", "SBIN")
        b.save_state(self.path)
        program = """import os,sqlite3,sys
db=sqlite3.connect(sys.argv[1])
db.execute("BEGIN IMMEDIATE")
db.execute("UPDATE strategy_checkpoint SET payload='uncommitted'")
os._exit(24)
"""
        process = subprocess.run([sys.executable, "-B", "-c", program, str(self.path)], timeout=15)
        self.assertEqual(process.returncode, 24)
        self.assertEqual(self.restore().get_strategy("old").symbol, "SBIN")

    def test_concurrent_claims(self):
        b = StrategyEngine(timeframe=1)
        c = Mock()
        c.get_live_freshness.side_effect = lambda names, **kw: {names[0]: {"is_fresh": True}}
        c.get_live_candles.side_effect = lambda *a, **kw: candles([100, 101])
        for name in ("a", "b", "c"):
            b.create_strategy(name, name)
            b.set_signal_rules(name, entry=("close", ">", 100))
        b.save_state(self.path)
        b.start()
        with patch.object(cal, "_now", return_value=cal._local("2026-01-27T09:17:05")):
            result = b.run_multi_strategy_cycle(c, lambda e: e["signal"])
            self.assertTrue(all(item["result"] == "BUY" for item in result.values()))
            r = self.restore()
            r.start()
            self.assertFalse(r.run_signal_cycle(c, print))

    def test_saved_live_protective_intent(self):
        with broker() as (b, c, step, state):
            b.set_auto_protection("trend", stoploss=3)
            b.save_state(self.path)
            b.start()
            step(0, 105)
            state.fill("1")
            step(1, 104)
            with patch("breezex.placement.squareoff", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                step(1, 101)
            saved = self.restore().get_recovery_status()["live"]["trend"]
            self.assertEqual(saved["held_quantity"], 2)
            self.assertEqual(saved["intent"]["side"], "SELL")
            self.assertEqual(saved["intent"]["trigger"], "PROTECTION")

    def test_abrupt_process_termination(self):
        program = """import os,sys
from breezex import StrategyEngine
b=StrategyEngine()
b.save_state(sys.argv[1])
b.create_strategy("a","SBIN")
b.schedule_strategy("a",interval_minutes=1)
b.start()
b.run_pending(lambda _: os._exit(23), at="2026-01-27T09:30")
"""
        process = subprocess.run([sys.executable, "-B", "-c", program, str(self.path)], timeout=15)
        self.assertEqual(process.returncode, 23)
        r = self.restore()
        r.start()
        self.assertFalse(r.run_pending(print, at="2026-01-27T09:30"))
