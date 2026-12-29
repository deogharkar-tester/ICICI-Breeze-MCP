from unittest import TestCase
from unittest.mock import Mock, patch

from breezex import OrderOutcomeUnknown, ValidationError
from checks.check_strategy_modes import broker
from checks.check_strategy_execution import simulation


class AutomationModeTests(TestCase):
    def setUp(self):
        self.bot, self.client, self.step, self.state = self.enterContext(broker())

    def status(self):
        return self.bot.get_auto_execution("trend")

    def test_explicit_opt_in(self):
        self.bot.clear_auto_execution("trend")
        self.assertEqual(self.bot.get_strategy("trend").config.mode, "PAPER")
        for args in [dict(), dict(mode="LIVE"), dict(mode="LIVE", confirm_live=1),
                     dict(mode="PAPER", confirm_live=True), dict(mode="OTHER")]:
            with self.assertRaises(ValidationError):
                self.bot.set_auto_execution("trend", self.client, quantity=2, **args)
        self.client.set_trading_mode("PAPER")
        with self.assertRaises(ValidationError):
            self.bot.set_auto_execution("trend", self.client, mode="LIVE", confirm_live=True, quantity=1)
        self.bot.set_auto_execution("trend", self.client, quantity=1)
        self.assertEqual(self.status()["mode"], "PAPER")
        self.assertFalse(self.state.calls)

    def test_acknowledgement_and_exit(self):
        self.assertEqual(self.bot.get_strategy("trend").config.mode, "LIVE")
        self.bot.start()
        self.assertEqual(self.step(0, 101)["execution"]["status"], "SUBMITTED")
        self.assertEqual(self.status()["held_quantity"], 0)
        self.assertIsNone(self.step(1, 99))
        self.assertEqual(len(self.state.calls), 1)
        self.assertEqual(self.bot.get_reentry_status("trend")["trades_today"], 0)
        self.state.fill("1")
        self.assertEqual(self.step(2, 101)["trigger"], "ORDER_UPDATE")
        self.assertEqual(self.bot.get_reentry_status("trend")["trades_today"], 1)
        self.assertEqual(self.status()["held_quantity"], 2)
        self.assertEqual(self.step(3, 99)["execution"]["action"], "EXIT")
        self.assertEqual(self.status()["held_quantity"], 2)
        self.state.fill("2")
        self.step(4, 99)
        self.assertEqual(self.status()["held_quantity"], 0)
        self.assertFalse(self.client._stream.ticks.paper.orders)
        self.assertTrue(all(o.trading_mode == "LIVE" and o.validity == "IOC" for o in self.state.calls))

    def test_change_away_and_back(self):
        self.bot.start()
        self.client.set_trading_mode("PAPER")
        self.client.set_trading_mode("LIVE", confirm_live=True)
        with self.assertRaises(ValidationError):
            self.step(0, 101)
        self.assertFalse(self.state.calls)

    def test_open_broker_order_and_existing_position(self):
        self.bot.start()
        self.state.orders = [dict(stock_code="RELIND", status="OPEN")]
        self.assertEqual(self.step(0, 101)["execution"]["status"], "BLOCKED")
        self.state.orders = []
        self.state.net = 1
        self.assertEqual(self.step(1, 102)["execution"]["reason"], "POSITION_CHANGED")
        self.assertFalse(self.state.calls)

    def test_uncertain_outcome_locks_writes(self):
        self.bot.start()
        with patch("breezex.placement.submit", side_effect=OrderOutcomeUnknown("unknown")) as write:
            self.assertEqual(self.step(0, 101)["execution"]["status"], "UNKNOWN")
            with self.assertRaises(ValidationError):
                self.step(1, 102)
            write.assert_called_once()
        self.bot.stop()
        with self.assertRaises(ValidationError):
            self.bot.clear_auto_execution("trend")

    def test_partial_entry_and_exit(self):
        self.bot.start()
        self.step(0, 101)
        self.state.fill("1", units=1)
        update = self.step(1, 101)["execution"]
        self.assertEqual(update["filled_quantity"], 1)
        self.step(2, 99)
        self.assertEqual(self.state.calls[-1].quantity, 1)

    def test_partial_exit(self):
        self.bot.start()
        self.step(0, 101)
        self.state.fill("1")
        self.step(1, 101)
        self.step(2, 99)
        self.state.fill("2", units=1)
        self.step(3, 99)
        self.assertEqual(self.status()["held_quantity"], 1)
        self.assertIsNone(self.bot.get_reentry_status("trend")["last_exit_at"])
        self.step(4, 98)
        self.assertEqual(self.state.calls[-1].quantity, 1)

    def test_rejected_entry(self):
        self.bot.start()
        self.step(0, 101)
        self.state.details["1"].update(status="REJECTED", executed_quantity=0, pending_quantity=0)
        self.assertEqual(self.step(1, 101)["reason"], "REJECTED")
        self.assertEqual(self.bot.get_reentry_status("trend")["trades_today"], 0)

    def test_missing_confirmation_retains_pending(self):
        self.bot.start()
        self.step(0, 101)
        self.state.fill("1")
        self.state.net = 0
        with self.assertRaises(ValidationError):
            self.step(1, 102)
        self.assertEqual(self.status()["pending_order_id"], "1")
        self.bot.stop()
        self.state.net = 2
        self.assertEqual(self.bot.refresh_live_execution("trend")["reason"], "FILLED")
        self.assertEqual(len(self.state.calls), 1)

    def test_changed_ownership(self):
        self.bot.start()
        self.step(0, 101)
        self.state.fill("1")
        self.step(1, 102)
        self.state.trades.append(dict(self.state.trades[0], order_id="EXTERNAL"))
        self.assertEqual(self.step(2, 99)["execution"]["reason"], "POSITION_CHANGED")
        self.assertEqual(len(self.state.calls), 1)

    def test_protective_exit(self):
        self.bot.set_auto_protection("trend", stoploss=4)
        self.bot.start()
        self.step(0, 105)
        self.state.fill("1")
        self.step(1, 104)
        self.assertEqual(self.bot.get_auto_protection("trend")["stop_price"], 101)
        event = self.step(1, 100)
        self.assertEqual(event["trigger"], "PROTECTION")
        self.assertEqual(event["execution"]["status"], "SUBMITTED")
        self.assertIsNone(self.step(1, 99))
        self.assertEqual(len(self.state.calls), 2)

    def test_quote_changed_before_write(self):
        self.bot.start()
        with patch("breezex.requests.budget.acquire", side_effect=lambda: setattr(
                self.client.get_cached_tick, "return_value", None)):
            result = self.step(0, 101)
        self.assertEqual(result["execution"]["reason"], "STALE_QUOTE")
        self.assertFalse(self.state.calls)

    def test_failed_callback_retains_pending(self):
        self.bot.start()
        with self.assertRaises(RuntimeError):
            self.step(0, 101, Mock(side_effect=RuntimeError))
        self.assertIsNone(self.step(1, 101))
        self.assertEqual(len(self.state.calls), 1)

    def test_dated_nfo_round_trip(self):
        self.bot.clear_auto_execution("trend")
        symbol = "NIFTY 29 DEC 2026 25000 CALL"
        self.bot.update_strategy("trend", symbol=symbol, exchange="NFO", index_expiry="2026-12-29")
        self.client.get_live_freshness.return_value = {symbol: {"is_fresh": True}}
        self.bot.set_auto_execution("trend", self.client, mode="LIVE", confirm_live=True, quantity=65)
        self.bot.start()
        self.step(0, 101)
        self.state.fill("1")
        self.step(1, 101)
        self.step(2, 99)
        self.state.fill("2")
        self.step(3, 99)
        self.assertEqual(self.status()["held_quantity"], 0)
        self.assertEqual([o.quantity for o in self.state.calls], [65, 65])

    def test_incomplete_tradebook_never_unlocks(self):
        self.bot.start()
        self.step(0, 101)
        self.state.fill("1")
        self.state.trades[0]["executed_quantity"] = 1
        with self.assertRaises(ValidationError):
            self.step(1, 101)
        self.assertEqual(self.status()["pending_order_id"], "1")
        self.assertEqual(self.status()["held_quantity"], 0)

    def test_live_unsupported_bindings(self):
        self.bot.clear_auto_execution("trend")
        with self.assertRaises(ValidationError):
            self.bot.set_auto_execution("trend", self.client, allocation_percent=10, mode="LIVE", confirm_live=True)
        with self.assertRaises(ValidationError):
            self.bot.set_fno_execution("trend", self.client, product="FUT")
        with self.assertRaises(ValidationError):
            self.bot.set_portfolio_risk(self.client, max_loss=100)
        with simulation() as (bot, client, _):
            bot.set_strategy_risk("trend", max_loss=100)
            bot.clear_auto_execution("trend")
            client.set_trading_mode("LIVE", confirm_live=True)
            with self.assertRaises(ValidationError):
                bot.set_auto_execution("trend", client, quantity=2, mode="LIVE", confirm_live=True)
