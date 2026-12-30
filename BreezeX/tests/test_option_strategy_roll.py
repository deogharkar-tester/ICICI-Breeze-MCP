from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from breezex import OptionStrategyEngine, StrategyEngine, ValidationError
from checks.check_option_strategy_roll import bind, expiries, market, quote_preview
from checks.check_option_strategy_execution import depth
from checks.check_strategy_recovery import fresh_client


def extended(target, timeout):
    expiries(target, timeout)
    with ZipFile(target) as archive:
        files = {key: archive.read(key) for key in archive.namelist()}
    files["FONSEScripMaster.txt"] += b"""14,NIFTY,NIFTY 50,65,10,FUTIDX,05-Jan-2027,0,XX
15,NIFTY,NIFTY 50,65,5,OPTIDX,29-Dec-2026,25100,CE
"""
    with ZipFile(target, "w") as archive:
        for key, data in files.items():
            archive.writestr(key, data)


class RollTests(TestCase):
    def setUp(self):
        self.bot, self.client, self.prices, self.poll = self.enterContext(market(download=extended))
        self.book = self.client._stream.ticks.paper
        self.call, self.put = bind(self.bot, self.client, self.prices)

    def start(self, **settings):
        self.bot.set_auto_roll("trend", **settings)
        self.bot.start()
        self.assertEqual(self.poll(0, 25000)["execution"]["status"], "FILLED")

    def test_strike_roll_and_exit(self):
        self.bot.set_combined_premium_protection("trend", target=30)
        self.bot.set_leg_protection("trend", "call", stoploss=15)
        self.start(strike_move=50)
        self.assertIsNone(self.bot.preview_roll("trend"))
        preview = self.bot.preview_roll("trend", direction="UP")
        for row in preview["legs"].values():
            self.prices[row["contract"]["symbol"]] = 95
        self.assertIsNone(self.poll(0, 25049))
        event = self.poll(0, 25050)
        report = event["execution"]
        self.assertEqual((event["reason"], report["action"]), ("STRIKE_ROLL", "ROLL"))
        self.assertEqual(len(self.book.open_costs), 2)
        self.assertNotIn((self.call, "NFO"), self.book.open_costs)
        self.assertEqual(self.bot.get_auto_roll("trend")["count"], 1)
        self.assertEqual(self.bot.get_reentry_status("trend")["trades_today"], 2)
        self.assertEqual(self.bot.get_combined_premium_protection("trend")["entry_premium"], 190)
        self.assertEqual(self.bot.get_leg_protection("trend", "call")["stop_premium"], 110)
        self.assertEqual(self.bot.get_execution_journal("trend")[-1]["closed_legs"], report["closed_legs"])
        self.assertIsNone(self.poll(0, 25000))
        self.assertEqual(self.poll(1, 24950)["execution"]["status"], "FILLED")
        self.assertFalse(self.book.open_costs)

    def test_down_and_cooldown(self):
        self.start(strike_move=50, max_rolls=2, cooldown_seconds=60)
        self.prices["NIFTY"] = 24950
        preview = quote_preview(self.bot, self.prices)
        self.assertEqual(preview["legs"]["call"]["contract"]["strike"], 24950)
        self.assertEqual(self.poll(0, 24950)["reason"], "STRIKE_ROLL")
        self.assertIsNone(self.poll(0, 25000))
        self.prices.update({self.call: 105, self.put: 85})
        self.assertEqual(self.poll(1, 25000)["reason"], "STRIKE_ROLL")

    def test_rollover_priority_and_checkpoint(self):
        self.start(rollover_days=1, rollover_time="10:01", strike_move=50)
        quote_preview(self.bot, self.prices, next_expiry=True)
        self.assertIsNone(self.poll(0, 25000))
        event = self.poll(1, 25050)
        self.assertEqual(event["reason"], "EXPIRY_ROLLOVER")
        active = self.bot.get_auto_execution("trend")["active_legs"]
        self.assertEqual(active["call"]["contract"]["expiry"], date(2027, 1, 5))
        self.assertEqual(active["call"]["contract"]["strike"], 25000)
        path = Path(self.enterContext(TemporaryDirectory())) / "roll.sqlite"
        self.bot.save_state(path)
        restored = StrategyEngine.restore_state(path, client=fresh_client(self.client))
        self.assertEqual(restored.get_auto_roll("trend"), self.bot.get_auto_roll("trend"))
        self.assertEqual(restored.get_auto_execution("trend")["active_legs"], active)

    def test_missing_quote_then_retry(self):
        self.start(strike_move=50)
        before = self.book.open_costs.copy()
        self.assertEqual(self.poll(0, 25050)["execution"]["status"], "BLOCKED")
        self.assertEqual(self.book.open_costs, before)
        self.assertEqual(self.bot.get_auto_roll("trend")["count"], 0)
        quote_preview(self.bot, self.prices)
        self.assertEqual(self.poll(0, 25050)["execution"]["status"], "FILLED")

    def test_last_fill_failure_rolls_back_everything(self):
        self.start(strike_move=50)
        self.prices["NIFTY"] = 25050
        quote_preview(self.bot, self.prices)
        before = self.book.open_costs.copy()
        place = type(self.book).place
        def partial(book, order, price):
            oid = place(book, order, price)
            if len(book.journal) == 4:
                book.orders[oid].update(status="PARTIAL", filled_quantity=1)
            return oid
        with patch.object(type(self.book), "place", partial):
            report = self.poll(0, 25050)["execution"]
        self.assertTrue(report["rollback"])
        self.assertEqual(report["status"], "BLOCKED")
        self.assertEqual(self.book.open_costs, before)
        self.assertEqual(len(self.book.orders), 2)
        self.assertEqual(len(self.book.journal), 2)
        self.assertFalse(self.book.realized)

    def test_exit_signal_wins(self):
        self.start(strike_move=50)
        self.assertEqual(self.poll(1, 24950)["execution"]["action"], "EXIT")
        self.assertFalse(self.book.open_costs)

    def test_limits(self):
        self.bot.set_reentry_rules("trend", max_trades=1)
        self.start(strike_move=50)
        self.assertEqual(self.poll(0, 25050)["execution"]["reason"], "MAX_TRADES")
        self.assertEqual(len(self.book.orders), 2)

    def test_no_reopening_individually_closed_legs(self):
        self.bot.set_leg_protection("trend", "call", target=5, exit_scope="LEG")
        self.start(strike_move=50)
        self.prices[self.call] = 95
        self.assertEqual(self.poll(0, 25050)["reason"], "LEG_TARGET")
        self.assertIsNone(self.bot.preview_roll("trend"))
        self.assertIsNone(self.poll(0, 25050))

    def test_overlapping_contract_liquidity(self):
        self.bot.clear_auto_execution("trend")
        plan = OptionStrategyEngine().vertical_spread("NIFTY", strikes=[25000, 25050])
        self.bot.set_multileg_execution("trend", self.client, require_depth=True, **plan.to_automation_kwargs())
        self.prices.update({r["symbol"]: 100 for r in plan.resolve_legs(self.client).values()})
        with patch.object(self.client._stream.depth, "cached", side_effect=lambda *_: depth(self.prices, "", 65)):
            self.start(strike_move=50)
            self.prices["NIFTY"] = 25050
            quote_preview(self.bot, self.prices)
            report = self.poll(0, 25050)["execution"]
        self.assertEqual(report["reason"], "NO_LIQUIDITY")
        self.assertEqual(len(self.book.journal), 2)

    def test_hedge_moves_to_later_future(self):
        self.bot.clear_auto_execution("trend")
        plan = OptionStrategyEngine().synthetic_futures("NIFTY", strike=25000)
        self.bot.set_multileg_execution("trend", self.client, **plan.to_automation_kwargs())
        hedge = self.bot.set_delta_hedging("trend", max_lots=1, risk_free_rate=.06, iv=.2)
        old = hedge["contract"]["symbol"]
        self.prices[old] = 25020
        self.start(rollover_days=1, rollover_time="10:00")
        preview = quote_preview(self.bot, self.prices)
        self.prices[preview["future"]] = 25040
        self.assertEqual(self.poll(0, 25000)["execution"]["status"], "FILLED")
        self.assertNotIn((old, "NFO"), self.book.open_costs)
        self.assertEqual(self.book.open_costs[preview["future"], "NFO"][0], -65)

    def test_validation_and_clear(self):
        for settings in ({}, dict(strike_move=0), dict(rollover_days=True), dict(rollover_days=-1),
                         dict(strike_move=50, max_rolls=0), dict(rollover_days=0, rollover_time="25:30")):
            with self.assertRaises(ValidationError):
                self.bot.set_auto_roll("trend", **settings)
        self.bot.set_auto_roll("trend", strike_move=50)
        self.bot.clear_auto_roll("trend")
        self.assertIsNone(self.bot.get_auto_roll("trend"))
        self.start(strike_move=50)
        with self.assertRaises(ValidationError):
            self.bot.clear_auto_roll("trend")

    def test_changed_lot_size_blocks_rollover(self):
        from breezex.instrument_frame import _frame

        self.start(rollover_days=1, rollover_time="10:00")
        frame = _frame(self.client._instrument_dir).copy()
        frame.loc[frame.expiry.dt.date == date(2027, 1, 5), "lot_size"] = 50
        with patch("breezex.automation_fno._frame", return_value=frame):
            result = self.poll(0, 25000)["execution"]
        self.assertEqual(result["reason"], "ROLL_LOT_SIZE_CHANGED")
        self.assertIn((self.call, "NFO"), self.book.open_costs)
        self.assertEqual(self.bot.get_auto_roll("trend")["count"], 0)
