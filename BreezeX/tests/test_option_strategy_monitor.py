from datetime import timedelta
from unittest import TestCase
from unittest.mock import Mock, patch

from breezex import InvalidExpiryError, MarketDataUnavailableError, OptionStrategyEngine, ValidationError
from breezex import trading_calendar as cal
from checks.check_option_strategy_monitor import market, ticks
from checks.check_option_strategy_stock import stock_options
from tests.test_ticks import packet


class PremiumMonitorTests(TestCase):
    def setUp(self):
        _, self.client, self.prices, _ = self.enterContext(market())
        self.engine = OptionStrategyEngine()
        self.plan = self.engine.straddle("NIFTY", lots=2)
        self.watch = self.plan.monitor_premium(self.client, spot_price=25000)
        self.symbols = self.watch.symbols
        self.quotes = dict(zip(self.symbols, (100, 80)))

    def test_supplied_values_and_sizes(self):
        for direction, sign in (("LONG", -1), ("SHORT", 1)):
            plan = self.engine.straddle("NIFTY", strike=25000, direction=direction, lots=2)
            report = plan.monitor_premium(self.client).snapshot(premiums=self.quotes)
            self.assertEqual(report["gross_premium"], 23400)
            self.assertEqual(report["net_premium"], 23400 * sign)
            self.assertEqual(plan.get_combined_premium(self.client, premiums=self.quotes), 180)
            self.assertEqual(plan.get_synthetic_futures_price(self.client, premiums=self.quotes), 25020)

    def test_synthetic_direction_independent(self):
        for direction, net in (("LONG", -1300), ("SHORT", 1300)):
            plan = self.engine.synthetic_futures("NIFTY", strike=25000, direction=direction)
            report = plan.monitor_premium(self.client).snapshot(premiums=self.quotes)
            self.assertEqual(report["net_premium"], net)
            self.assertEqual(report["synthetic_futures_price"], 25020)

    def test_ratio_and_ineligible_pair(self):
        plan = self.engine.ratio_spread("NIFTY", lots=3, strike=25000)
        monitor = plan.monitor_premium(self.client)
        prices = dict(zip(monitor.symbols, (100, 40)))
        report = monitor.snapshot(premiums=prices)
        self.assertEqual(report["combined_premium"], 180)
        self.assertEqual(report["net_premium"], -3900)
        self.assertIsNone(report["synthetic_futures_price"])
        with self.assertRaises(ValidationError):
            plan.get_synthetic_futures_price(self.client, premiums=prices)

    def test_stock_not_premium(self):
        with market(download=stock_options) as (_, client, _, _):
            plan = self.engine.covered_call("RELIANCE", stock_entry=1200, strike=1250)
            monitor = plan.monitor_premium(client)
            self.assertEqual(len(monitor.symbols), 1)
            self.assertEqual(monitor.snapshot(premiums={monitor.symbols[0]: 20})["net_premium"], 10000)

    def test_age_and_quote_span(self):
        monitor = self.plan.monitor_premium(self.client, spot_price=25000, max_skew_seconds=1)
        for age in (-1, 2, 6):
            data = ticks(self.symbols, (100, 80))
            data[self.symbols[0]]["last_trade_time"] -= timedelta(seconds=age)
            with patch.object(self.client._stream.ticks, "cached", return_value=data) as cached:
                with self.assertRaises(MarketDataUnavailableError):
                    monitor.snapshot()
                cached.assert_called_once_with(self.symbols, 5)

    def test_pinned_updates_and_recovery(self):
        frames = [{}, ticks(self.symbols, (100, 80)), {}, ticks(self.symbols, (112, 75))]
        self.prices["NIFTY"] = 25050
        with patch.object(self.client._stream.ticks, "cached", side_effect=frames), patch(
                "breezex.option_monitor.sleep") as pause, patch("breezex.option_selection._frame",
                                                               side_effect=AssertionError):
            updates = list(self.watch.updates(samples=4))
        self.assertEqual(pause.call_count, 3)
        self.assertEqual([u["status"] for u in updates], ["UNAVAILABLE", "OK", "UNAVAILABLE", "OK"])
        self.assertNotIn("combined_premium", updates[2])
        self.assertEqual(updates[-1]["change"], dict(combined_premium=7, synthetic_futures_price=17,
                                                    net_premium=-910))

    def test_validation_and_expiry(self):
        with self.assertRaises(MarketDataUnavailableError):
            self.watch.snapshot(premiums={})
        with self.assertRaises(ValidationError):
            self.watch.snapshot(premiums={**self.quotes, self.symbols[0]: 12.01})
        for kwargs in (dict(samples=0), dict(interval_seconds=0), dict(samples=True)):
            with self.assertRaises(ValidationError):
                next(self.watch.updates(**kwargs))
        with patch.object(cal, "_now", return_value=cal._local("2026-12-29T15:30")):
            with self.assertRaises(InvalidExpiryError):
                self.watch.snapshot(premiums=self.quotes)

    def test_socket_cache_round_trip(self):
        socket = Mock(connected=True)
        self.enterContext(patch("breezex.contracts.today", return_value=cal._now().date()))
        with patch("breezex.stream._auth", return_value={}), patch("breezex.stream._new_socket", return_value=socket):
            self.client.ws_connect()
            try:
                joined = self.client.ws_subscribe(self.symbols)
                send = dict(c.args for c in socket.on.call_args_list)["stock"]
                for name, price in self.quotes.items():
                    data = packet(joined[name], price, 23)
                    data[-2] = cal._now().timestamp()
                    send(data)
                self.assertEqual(self.watch.snapshot()["combined_premium"], 180)
                self.client.ws_unsubscribe(self.symbols)
                with self.assertRaises(MarketDataUnavailableError):
                    self.watch.snapshot()
            finally:
                self.client.ws_disconnect()
