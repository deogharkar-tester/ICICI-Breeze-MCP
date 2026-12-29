from datetime import timedelta
from unittest import TestCase
from unittest.mock import patch

from breezex import ValidationError, trading_calendar as cal
from checks.check_strategy_fno import market


class FnoTests(TestCase):
    def setUp(self):
        self.bot, self.client, self.prices, self.poll = self.enterContext(market())

    def bind(self, product="CALL", **kwargs):
        return self.bot.set_fno_execution("trend", self.client, product=product, **kwargs)

    def preview(self, spot=25000):
        return self.bot.preview_fno_contract("trend", spot_price=spot)

    def test_ladder_and_ties(self):
        for side, mode, strike in [("CE", "ITM", 24950), ("CALL", "OTM", 25050),
                                   ("PE", "ITM", 25050), ("PUT", "OTM", 24950),
                                   ("CALL", "ATM", 25000)]:
            self.bind(side, strike=mode)
            self.assertEqual(self.preview(25025)["strike"], strike)
            self.bot.clear_auto_execution("trend")

    def test_pin_and_reselect(self):
        self.bind(lots=2)
        symbol = self.preview()["symbol"]
        self.prices[symbol] = 101
        self.bot.start()
        entry = self.poll(0, 25000)["execution"]
        self.assertEqual(entry["quantity"], 130)
        self.assertEqual(self.preview(25050)["symbol"], symbol)
        self.assertEqual(self.poll(1, 25050)["execution"]["reason"], "POSITION_EXISTS")
        self.prices[symbol] = 91
        report = self.poll(2, 24950)["execution"]
        self.assertEqual(report["contract"]["symbol"], symbol)
        self.assertEqual(report["fill_price"], 91)
        self.assertEqual(self.client.get_net_quantity(symbol, mode="PAPER"), 0)
        self.assertIsNone(self.bot.get_auto_execution("trend")["active_contract"])
        self.assertEqual(self.preview(25050)["strike"], 25050)

    def test_future(self):
        self.bind("FUT")
        name = self.preview()["symbol"]
        self.assertEqual(name, "NIFTY 29 DEC 2026 FUT")
        self.prices[name] = 25100
        self.bot.start()
        self.assertEqual(self.poll(0, 25000)["execution"]["fill_price"], 25100)
        self.assertEqual(self.poll(1, 24950)["execution"]["status"], "FILLED")

    def test_put_protection(self):
        self.bind("PUT", strike=25000)
        self.bot.set_auto_protection("trend", stoploss=5)
        symbol = self.preview()["symbol"]
        self.prices[symbol] = 110
        self.bot.start()
        self.poll(0, 25000)
        self.assertEqual(self.bot.get_auto_protection("trend")["stop_price"], 105)
        self.prices[symbol] = 104
        exit_event = self.poll(0, 25050)
        self.assertEqual(exit_event["reason"], "STOPLOSS")
        self.assertEqual(exit_event["execution"]["contract"]["symbol"], symbol)
        self.assertEqual(exit_event["execution"]["status"], "FILLED")
        self.assertIsNone(self.bot.get_auto_execution("trend")["active_contract"])

    def test_expiry_and_lot_change(self):
        self.bind(expiry=1)
        self.assertEqual(self.preview()["lot_size"], 50)
        self.bot.clear_auto_execution("trend")
        self.bind(expiry="2027-01-05")
        self.assertEqual(self.preview()["symbol"], "NIFTY 05 JAN 2027 25000 CALL")

    def test_missing_derivative_quote(self):
        self.bind()
        self.bot.start()
        event = self.poll(0, 25000)
        self.assertEqual(event["execution"]["reason"], "STALE_QUOTE")
        self.assertIsNone(self.bot.get_auto_execution("trend")["active_contract"])
        self.assertEqual(self.bot.get_reentry_status("trend")["trades_today"], 0)

    def test_no_unlisted_fallback(self):
        self.bind(strike="ITM", steps=2)
        with self.assertRaises(ValidationError):
            self.preview()
        self.bot.start()
        self.assertEqual(self.poll(0, 25000)["execution"]["status"], "BLOCKED")

    def test_risk_sizing(self):
        self.client.allocate_capital("trend", 50000, total_capital=50000, mode="PAPER")
        self.bind(risk_percent=1)
        self.bot.set_auto_protection("trend", stoploss=5)
        plan = self.bot.preview_auto_quantity("trend", entry_price=100, spot_price=25000)
        self.assertEqual(plan["quantity"], 65)
        self.prices[self.preview()["symbol"]] = 100
        self.bot.start()
        self.assertEqual(self.poll(0, 25000)["execution"]["quantity"], 65)

    def test_expired_and_missing(self):
        for expiry in ("2026-12-27", 10):
            self.bind(expiry=expiry)
            with self.assertRaises(ValidationError):
                self.preview()
            self.bot.clear_auto_execution("trend")

    def test_invalid_configuration(self):
        for options in [dict(lots=True), dict(product="FUT", strike=100), dict(product="INDEX"),
                        dict(steps=0), dict(expiry=False), dict(lots=2, risk_percent=1),
                        dict(strike="bad"), dict(steps=2, strike="ATM")]:
            with self.assertRaises(ValidationError):
                self.bind(**options)
        self.assertIsNone(self.bot.get_auto_execution("trend"))

    def test_tick_uses_derivative_ltp(self):
        self.bot.update_strategy("trend", trigger="TICK")
        self.bind()
        name = self.preview()["symbol"]
        self.prices.update({"NIFTY": 25000, name: 111})
        self.bot.start()
        import pandas as pd
        start = cal._now().replace(tzinfo=None, second=0)
        self.client.get_live_candles.return_value = pd.DataFrame([dict(
            timestamp=start, candle_end=start+timedelta(minutes=1), close=25000, is_closed=False)])
        report = self.bot.run_signal_cycle(self.client, lambda e: e["execution"])["trend"]
        self.assertEqual(report["fill_price"], 111)

    def test_protect_after_underlying_close(self):
        self.bind()
        self.bot.set_auto_protection("trend", target=5)
        name = self.preview()["symbol"]
        self.prices[name] = 101
        self.bot.start()
        self.poll(0, 25000)
        self.prices[name] = 106
        cal._now.return_value = cal._now().replace(hour=15, minute=32)
        self.assertFalse(self.bot.get_market_status("trend")["eligible"])
        result = self.bot.run_signal_cycle(self.client, lambda e: e["execution"])
        self.assertEqual(result["trend"]["status"], "FILLED")
        self.assertFalse(self.bot.run_signal_cycle(self.client, lambda e: e))

    def test_stock_future(self):
        self.bot.update_strategy("trend", symbol="RELIANCE", exchange="NSE")
        self.bind("FUT")
        self.assertEqual(self.preview()["symbol"], "RELIANCE 29 DEC 2026 FUT")
        self.assertEqual(self.preview()["lot_size"], 500)

    def test_live_mode_rejected(self):
        self.bind()
        self.bot.start()
        self.client.set_trading_mode("LIVE", confirm_live=True)
        with patch.object(self.client, "place_order") as place, self.assertRaises(ValidationError):
            self.poll(0, 25000)
        place.assert_not_called()
