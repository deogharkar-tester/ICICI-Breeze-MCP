from unittest import TestCase
from unittest.mock import patch

from breezex import ValidationError
from checks.check_strategy_fno import market


class BasketTests(TestCase):
    def setUp(self):
        self.bot, self.client, self.prices, self.poll = self.enterContext(market())
        self.legs = dict(lower=dict(instrument="CALL", strike="ATM", direction="LONG"),
                         upper=dict(instrument="CE", strike="OTM", direction="SHORT"))
        self.book = self.client._stream.ticks.paper

    def bind(self, **protection):
        self.bot.set_multileg_execution("trend", self.client, legs=self.legs)
        if protection:
            self.bot.set_auto_protection("trend", **protection)
        preview = self.bot.preview_multileg_contracts("trend", spot_price=25000)
        self.lower, self.upper = [p["contract"]["symbol"] for p in preview.values()]
        self.prices.update({self.lower: 100, self.upper: 70})
        self.bot.start()

    def entry(self):
        return self.poll(0, 25000)["execution"]

    def assert_empty(self):
        self.assertFalse(self.book.open_costs)
        self.assertFalse(self.book.orders)
        self.assertFalse(self.book.journal)
        self.assertFalse(self.bot.get_auto_execution("trend")["active_legs"])
        self.assertEqual(self.bot.get_reentry_status("trend")["trades_today"], 0)

    def test_ratio_spread_pinned(self):
        self.legs["upper"]["lots"] = 2
        self.bind()
        report = self.entry()
        self.assertEqual(report["legs"]["upper"]["quantity"], 130)
        self.assertEqual(self.book.open_costs[self.upper, "NFO"][0], -130)
        self.assertIsNone(self.poll(0, 25000))
        self.assertEqual(self.poll(1, 25050)["execution"]["reason"], "POSITION_EXISTS")
        self.prices.update({self.lower: 90, self.upper: 64})
        result = self.poll(2, 24950)["execution"]
        self.assertEqual(result["gross_pnl"], 130)
        self.assertEqual(result["legs"]["upper"]["side"], "BUY")
        self.assertFalse(self.book.open_costs)
        self.assertEqual(self.bot.get_reentry_status("trend")["trades_today"], 1)

    def test_target_and_trade_limit(self):
        self.bot.set_reentry_rules("trend", max_trades=1)
        self.bind(target=300)
        self.entry()
        self.prices.update({self.lower: 110, self.upper: 75})
        event = self.poll(0, 25050)
        self.assertEqual((event["reason"], event["gross_pnl"]), ("TARGET", 325))
        self.assertFalse(self.book.open_costs)
        self.assertEqual(self.poll(1, 25000)["execution"]["reason"], "MAX_TRADES")

    def test_stop(self):
        self.bind(stoploss=300)
        self.entry()
        self.prices[self.upper] = 75
        self.assertEqual(self.poll(0, 25000)["reason"], "STOPLOSS")
        self.assertFalse(self.book.open_costs)

    def test_trailing(self):
        self.bind(trail_amount=200, step=100)
        self.entry()
        self.prices[self.lower] = 110
        self.assertIsNone(self.poll(0, 25000))
        self.assertEqual(self.bot.get_auto_protection("trend")["stop_price"], 400)
        self.prices[self.lower] = 106
        self.assertEqual(self.poll(0, 25000)["reason"], "TRAILING_STOPLOSS")

    def test_straddle(self):
        self.legs["upper"] = dict(instrument="PUT", strike="ATM", direction="LONG")
        self.bind()
        report = self.entry()
        self.assertEqual(report["legs"]["upper"]["side"], "BUY")
        self.assertTrue(self.upper.endswith("PUT"))

    def test_missing_quote(self):
        self.bind()
        del self.prices[self.upper]
        self.assertEqual(self.entry()["status"], "BLOCKED")
        self.assert_empty()

    def test_bad_tick(self):
        self.bind()
        self.prices[self.upper] = 70.01
        self.assertEqual(self.entry()["status"], "BLOCKED")
        self.assert_empty()

    def test_client_cap_on_second_leg(self):
        self.client.set_trade_limits(1, mode="PAPER")
        self.bind()
        with patch.object(self.book, "notify") as notify:
            self.assertEqual(self.entry()["status"], "BLOCKED")
            notify.assert_not_called()
        self.assert_empty()
        self.assertFalse(self.client._order_safety.recent)

    def test_rollback_second_fill(self):
        self.bind()
        original = type(self.book).place
        def fail(book, order, price):
            if book.orders:
                raise ValidationError("second leg rejected")
            return original(book, order, price)
        with patch.object(type(self.book), "place", fail):
            self.assertEqual(self.entry()["status"], "BLOCKED")
        self.assert_empty()
        self.assertEqual(self.poll(1, 25000)["execution"]["status"], "FILLED")

    def test_exit_rejection_preserves_both_positions(self):
        self.bind()
        self.entry()
        del self.prices[self.upper]
        self.assertEqual(self.poll(1, 24950)["execution"]["status"], "BLOCKED")
        self.assertEqual(len(self.book.open_costs), 2)
        self.prices[self.upper] = 68
        self.assertEqual(self.poll(2, 24950)["execution"]["status"], "FILLED")
        self.assertFalse(self.book.open_costs)

    def test_external_exit(self):
        self.bind()
        self.entry()
        self.client.exit_position(self.upper, price=70, paper_price=70)
        self.assertEqual(self.poll(1, 24950)["execution"]["status"], "BLOCKED")
        self.assertEqual(len(self.book.open_costs), 1)
        self.client.exit_position(self.lower, price=100, paper_price=100)
        self.assertIsNone(self.poll(2, 25000))
        self.assertFalse(self.bot.get_auto_execution("trend")["active_legs"])

    def test_duplicate_contract(self):
        self.legs["upper"]["strike"] = 25000
        self.bot.set_multileg_execution("trend", self.client, legs=self.legs)
        with self.assertRaises(ValidationError):
            self.bot.preview_multileg_contracts("trend", spot_price=25000)
        self.bot.start()
        self.assertEqual(self.entry()["status"], "BLOCKED")
        self.assert_empty()

    def test_invalid_inputs(self):
        for patch_values in (dict(direction="invalid"), dict(instrument="FUT", strike=None),
                             dict(lots=0), dict(lots=None), dict(unknown=True)):
            legs = dict(self.legs, upper=self.legs["upper"] | patch_values)
            with self.assertRaises(ValidationError):
                self.bot.set_multileg_execution("trend", self.client, legs=legs)
        with self.assertRaises(ValidationError):
            self.bot.set_multileg_execution("trend", self.client, legs={"one": self.legs["lower"]})

    def test_marks_disappear_during_staging(self):
        self.bind()
        with patch.object(self.client, "_guard_daily", side_effect=lambda mode: self.prices.pop(self.upper)):
            self.assertEqual(self.entry()["status"], "BLOCKED")
        self.assert_empty()

    def test_four_leg_wings(self):
        self.legs = dict(call=dict(instrument="CE", direction="SHORT"),
                         put=dict(instrument="PE", direction="SHORT"),
                         upper=dict(instrument="CE", direction="LONG", strike="OTM"),
                         lower=dict(instrument="PE", direction="LONG", strike="OTM"))
        self.bot.set_multileg_execution("trend", self.client, legs=self.legs)
        preview = self.bot.preview_multileg_contracts("trend", spot_price=25000)
        for p in preview.values():
            self.prices[p["contract"]["symbol"]] = 100 if p["units"] < 0 else 70
        self.bot.start()
        self.assertEqual(len(self.entry()["legs"]), 4)
        self.assertEqual(self.poll(1, 24950)["execution"]["gross_pnl"], 0)
        self.assertFalse(self.book.open_costs)

    def test_live_rejected(self):
        self.bind()
        self.client.set_trading_mode("LIVE", confirm_live=True)
        with self.assertRaises(ValidationError):
            self.entry()
        self.assert_empty()
