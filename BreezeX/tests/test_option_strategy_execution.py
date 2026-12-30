from dataclasses import replace
from datetime import timedelta
from unittest import TestCase
from unittest.mock import patch

from breezex import ValidationError
from checks.check_option_strategy_execution import depth, market, setup


class SequencingTests(TestCase):
    def setUp(self):
        self.bot, self.client, self.prices, self.poll = self.enterContext(market())
        self.book = self.client._stream.ticks.paper

    def bind(self, **settings):
        self.buy, self.sell = setup(self.bot, self.client, self.prices, **settings)
        self.bot.start()

    def test_default_fill_order_and_identity(self):
        self.bind()
        entry = self.poll(0, 25000)["execution"]
        self.assertEqual(entry["execution_sequence"], ("long_call", "short_call"))
        self.assertEqual(list(entry["legs"]), ["short_call", "long_call"])
        for name, row in entry["legs"].items():
            self.assertEqual(self.book.orders[row["order_id"]]["order"].tradingsymbol, row["symbol"])
        self.prices.update({self.buy: 110, self.sell: 42})
        exit_event = self.poll(1, 24950)["execution"]
        self.assertEqual(exit_event["gross_pnl"], 390)
        self.assertEqual(exit_event["execution_sequence"], ("short_call", "long_call"))
        self.assertEqual([r["tradingsymbol"] for r in self.book.journal], [self.buy,self.sell,self.sell,self.buy])
        self.assertFalse(self.book.open_costs)

    def test_custom_sequence_frozen_and_reversed(self):
        names = ["short_call", "long_call"]
        self.bind(sequence=names)
        names.clear()
        config = self.bot.get_auto_execution("trend")
        self.assertEqual(config["entry_sequence"], ("short_call", "long_call"))
        self.assertEqual(self.poll(0, 25000)["execution"]["execution_sequence"], config["entry_sequence"])
        self.assertEqual(self.poll(1, 24950)["execution"]["execution_sequence"], config["exit_sequence"])
        self.assertEqual([r["tradingsymbol"] for r in self.book.journal], [self.sell,self.buy,self.buy,self.sell])

    def test_invalid_settings(self):
        for sequence in (None, "SELL_FIRST", ["long_call"], ["short_call"]*2, ["long_call", "wrong"]):
            with self.assertRaises(ValidationError):
                setup(self.bot, self.client, self.prices, sequence=sequence)
        with self.assertRaises(ValidationError):
            setup(self.bot, self.client, self.prices, require_depth=1)

    def test_insufficient_liquidity_then_success(self):
        self.bind(require_depth=True)
        with patch.object(self.client._stream.depth, "cached",
                          side_effect=lambda *_: depth(self.prices, self.sell, 100)):
            blocked = self.poll(0, 25000)["execution"]
        self.assertEqual((blocked["reason"], blocked["observed_quantity"]), ("PARTIAL_LIQUIDITY", 65))
        self.assertFalse(blocked["rollback"])
        self.assertFalse(self.book.orders)
        self.assertEqual(self.bot.get_reentry_status("trend")["trades_today"], 0)
        self.assertEqual(self.bot.get_execution_journal("trend")[-1]["failed_leg"], "short_call")
        with patch.object(self.client._stream.depth, "cached",
                          side_effect=lambda *_: depth(self.prices, self.sell, 130)):
            self.assertEqual(self.poll(1, 25000)["execution"]["status"], "FILLED")

    def test_depth_disappears_before_commit(self):
        self.bind(require_depth=True)
        data = depth(self.prices, self.sell, 130)
        with patch.object(self.client._stream.depth, "cached", side_effect=[data, {}]), patch.object(
                self.book, "notify") as notify:
            result = self.poll(0, 25000)["execution"]
            notify.assert_not_called()
        self.assertEqual(result["reason"], "DEPTH_UNAVAILABLE")
        self.assertTrue(result["rollback"])
        self.assertFalse(self.book.orders or self.book.journal or self.book.open_costs)
        self.assertFalse(self.client._order_safety.recent)

    def test_marketability_and_stale_depth(self):
        self.bind(require_depth=True)
        data = depth(self.prices, self.sell, 130)
        data[self.buy]["levels"][0]["ask"] = 101
        with patch.object(self.client._stream.depth, "cached", return_value=data):
            self.assertEqual(self.poll(0, 25000)["execution"]["reason"], "NO_LIQUIDITY")
            data[self.buy]["exchange_time"] -= timedelta(seconds=10)
            self.assertEqual(self.poll(1, 25000)["execution"]["reason"], "DEPTH_UNAVAILABLE")
        self.assertFalse(self.book.orders)

    def test_staged_fill_quantity_mismatch(self):
        self.bind()
        place = type(self.book).place
        def partial(book, order, price):
            if order.quantity == 130:
                order = replace(order, quantity=65)
            return place(book, order, price)
        with patch.object(type(self.book), "place", partial):
            result = self.poll(0, 25000)["execution"]
        self.assertEqual(result["reason"], "INCOMPLETE_FILL")
        self.assertEqual(result["observed_quantity"], 65)
        self.assertEqual(result["filled_quantity"], 0)
        self.assertTrue(result["rollback"])
        self.assertFalse(self.book.orders or self.book.journal or self.book.open_costs)

    def test_partial_exit_keeps_both_legs(self):
        self.bind()
        self.poll(0, 25000)
        before = self.book.open_costs.copy()
        place = type(self.book).place
        def partial(book, order, price):
            oid = place(book, order, price)
            if order.quantity == 130:
                book.orders[oid].update(status="PARTIAL", filled_quantity=65)
            return oid
        with patch.object(type(self.book), "place", partial):
            report = self.poll(1, 24950)["execution"]
        self.assertEqual(report["status"], "BLOCKED")
        self.assertEqual(report["failed_leg"], "short_call")
        self.assertEqual(self.book.open_costs, before)
        self.assertEqual(len(self.book.journal), 2)
        self.assertEqual(len(self.bot.get_auto_execution("trend")["active_legs"]), 2)
        self.assertEqual(self.poll(2, 24950)["execution"]["status"], "FILLED")
        self.assertFalse(self.book.open_costs)
