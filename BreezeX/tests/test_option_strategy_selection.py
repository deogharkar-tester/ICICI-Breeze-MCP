from datetime import timedelta
from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch

from breezex import InvalidExpiryError, OptionStrategyEngine, ValidationError
from breezex import trading_calendar as cal
from checks.check_strategy_fno import market


class SelectionTests(TestCase):
    def setUp(self):
        self.bot, self.client, self.prices, _ = self.enterContext(market())
        self.draft = OptionStrategyEngine().build_strategy("Test", "NIFTY")
        self.call = self.draft.add_leg("call", instrument="CE", direction="LONG")

    def test_periods_and_dates(self):
        for selector in (0, "nearest", "current_week", "CURRENT_MONTH", "2026-12-29"):
            self.assertEqual(self.draft.resolve_expiry(self.client, expiry=selector), "2026-12-29")
        for selector in (1, "NEXT", "NEXT_WEEK"):
            self.assertEqual(self.draft.resolve_expiry(self.client, expiry=selector), "2027-01-05")
        for selector in (2, "NEXT_MONTH", "2026-12-30", "yesterday", -1):
            with self.assertRaises(InvalidExpiryError):
                self.draft.resolve_expiry(self.client, expiry=selector)

    def test_close_rolls_without_calendar_fallback(self):
        with patch.object(cal, "_now", return_value=cal._local("2026-12-29T15:30:00")):
            self.assertEqual(self.draft.resolve_expiry(self.client), "2027-01-05")
            for selector in ("CURRENT_WEEK", "CURRENT_MONTH", "2026-12-29"):
                with self.assertRaises(InvalidExpiryError):
                    self.draft.resolve_expiry(self.client, expiry=selector)

    def test_side_and_steps(self):
        for side, selector, expected in (("CE", "ITM", 24950), ("CE", "OTM", 25050),
                                         ("PE", "ITM", 25050), ("PE", "OTM", 24950)):
            draft = self.call.update_leg("call", instrument=side, strike=selector)
            self.assertEqual(draft.resolve_legs(self.client, spot_price=25000)["call"]["strike"], expected)
        two = self.call.update_leg("call", strike="OTM", steps=2)
        self.assertEqual(two.resolve_legs(self.client, spot_price=24950)["call"]["strike"], 25050)
        with self.assertRaises(ValidationError):
            two.resolve_legs(self.client, spot_price=25000)

    def test_one_spot_and_lower_tie(self):
        self.prices["NIFTY"] = 25025
        draft = self.call.add_leg("put", instrument="PE", direction="SHORT", lots=2)
        rows = draft.resolve_legs(self.client)
        self.client.get_cached_tick.assert_called_once_with("NIFTY", max_age_seconds=5)
        self.assertEqual([r["strike"] for r in rows.values()], [25000, 25000])
        self.assertEqual(rows["put"]["units"], -130)

    def test_missing_stale_future_or_invalid_spot(self):
        with self.assertRaises(ValidationError):
            self.call.resolve_legs(self.client)
        self.client.get_cached_tick.side_effect = None
        for age in (6, -1):
            self.client.get_cached_tick.return_value = dict(ltp=25000, last_trade_time=cal._now()-timedelta(seconds=age))
            with self.assertRaises(ValidationError):
                self.call.resolve_legs(self.client)
        for spot in (0, True, "NaN", -1):
            with self.assertRaises(ValidationError):
                self.call.resolve_legs(self.client, spot_price=spot)

    def test_fixed_stock_no_quote(self):
        draft = OptionStrategyEngine(exchange="NSE").build_strategy("Stock", "RELIANCE")
        draft = draft.add_leg("put", instrument="PE", direction="LONG", strike="1200.50")
        row = draft.resolve_legs(self.client)["put"]
        self.assertEqual((row["units"], row["tick_size"]), (500, Decimal("0.05")))
        self.client.get_cached_tick.assert_not_called()
        with self.assertRaises(ValidationError):
            draft.update_leg("put", strike="1200.50000000000001").resolve_legs(self.client)

    def test_mixed_expiries_use_actual_lot_sizes(self):
        draft = self.call.add_leg("later", expiry="NEXT_WEEK", instrument="CE", direction="SHORT")
        rows = draft.resolve_legs(self.client, spot_price=25000)
        self.assertEqual([r["units"] for r in rows.values()], [65, -50])
        with self.assertRaises(ValidationError):
            draft.pin_contracts(self.client, spot_price=25000).to_automation_kwargs()

    def test_pin_and_preview(self):
        draft = self.call.update_leg("call", expiry="CURRENT_WEEK").add_leg(
            "upper", expiry="CURRENT_WEEK", instrument="CE", direction="SHORT", strike="OTM")
        with self.assertRaises(ValidationError):
            draft.to_automation_kwargs()
        fixed = draft.pin_contracts(self.client, spot_price=25000)
        self.assertEqual(draft.legs[0].strike, "ATM")
        self.assertEqual(fixed.legs[0].expiry, "2026-12-29")
        self.bot.set_multileg_execution("trend", self.client, **fixed.to_automation_kwargs())
        rows = self.bot.preview_multileg_contracts("trend", spot_price=24950)
        self.assertEqual(rows["call"]["contract"]["strike"], 25000)
        self.assertFalse(self.client._stream.ticks.paper.orders)

    def test_duplicate_resolution_and_unlisted_side(self):
        draft = self.call.add_leg("other", instrument="CE", direction="SHORT", strike=25000)
        with self.assertRaises(ValidationError):
            draft.resolve_legs(self.client, spot_price=25000)
        with self.assertRaises(ValidationError):
            self.call.update_leg("call", expiry=1, instrument="PE").resolve_legs(self.client, spot_price=25000)

    def test_guards(self):
        with self.assertRaises(ValidationError):
            self.draft.resolve_legs(self.client)
        with self.assertRaises(ValidationError):
            OptionStrategyEngine(exchange="NSE").build_strategy("A", "NIFTY").resolve_expiry(self.client)
        with patch.object(self.client, "get_instrument_status", return_value={"fresh": False}):
            with self.assertRaises(ValidationError):
                self.draft.resolve_expiry(self.client)
        self.client.set_trading_mode("LIVE", confirm_live=True)
        with self.assertRaises(ValidationError):
            self.call.resolve_legs(self.client, spot_price=25000)
