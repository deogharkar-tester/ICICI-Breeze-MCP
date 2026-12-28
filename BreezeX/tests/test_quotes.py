from datetime import datetime, timedelta
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, StaleQuoteError, ValidationError, api
from breezex.trading_calendar import IST


class QuoteTests(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.t = BreezeX(api_key="test", api_secret="test", session_token="test",
                         auto_refresh=False, instrument_dir=folder)
        self.now = self.enterContext(patch("breezex.trading_calendar._now"))
        self.now.return_value = datetime(2026, 12, 24, 10, tzinfo=IST)
        self.fetch = self.enterContext(patch.object(api, "quote"))
        self.row = dict(stock_code="NIFTY", exchange_code="NSE", ltp="99.9",
                        previous_close="100", ltt="24-Dec-2026 09:59:00")
        self.fetch.return_value = {"data": [self.row]}

    def test_boundary_and_fields(self):
        self.row.update(best_bid_price="99.8", best_offer_price="100",
                        total_quantity_traded="0", open_interest="1000", high="NA")
        q = self.t.get_advanced_quote("NIFTY", require_fresh=True)
        self.assertEqual((q["age_seconds"], q["change"], q["change_pct"]), (60, -.1, -.1))
        self.assertEqual((q["volume"], q["open_interest"], q["spread"]), (0, 1000, .2))
        self.assertIsNone(q["high"])
        self.assertEqual(self.t.get_quote("NIFTY"), self.row)
        with self.assertRaises(StaleQuoteError):
            self.t.get_advanced_quote("NIFTY", max_age_seconds=59, require_fresh=True)

    def test_bad_times_and_fields(self):
        self.row.update(best_bid_price="0", previous_close="0")
        for stamp, reason in [(None, "missing_timestamp"), ("bad", "invalid_timestamp"),
                              ("24-Dec-2026 10:00:01", "future_timestamp"),
                              ("24-Dec-2026 09:14:59", "outside_session"),
                              ("23-Dec-2026 15:29:00", "outside_session")]:
            self.row["ltt"] = stamp
            q = self.t.get_advanced_quote("NIFTY", max_age_seconds=999999)
            self.assertEqual(q["freshness"], reason)
            self.assertFalse(q["is_fresh"])
            for key in ("bid", "spread", "change_pct", "open_interest"):
                self.assertIsNone(q[key])

    def test_closed_and_unknown(self):
        for year, reason in [(2026, "market_closed"), (2029, "calendar_unavailable")]:
            self.now.return_value = datetime(year, 12, 25, 10, tzinfo=IST)
            self.assertEqual(self.t.get_advanced_quote("NIFTY")["freshness"], reason)
            with self.assertRaises(StaleQuoteError):
                self.t.get_advanced_quote("NIFTY", require_fresh=True)

    def test_expiry(self):
        self.now.return_value = datetime(2026, 12, 29, 15, 31, tzinfo=IST)
        self.row.update(exchange_code="NFO", expiry_date="29-Dec-2026", right="C",
                        strike_price="25000", ltt="29-Dec-2026 15:30:59")
        q = self.t.get_advanced_quote("NIFTY", expiry="2026-12-29", side="CE", strike=25000)
        self.assertFalse(q["market_open"])

    def test_batch_age(self):
        self.fetch.side_effect = [{"data": [self.row]}, {"data": [
            dict(self.row, stock_code="ICIBAN", ltt="2026-12-24T04:30:00+00:00")]}]
        with patch("breezex.market_data.sleep") as pause:
            def advance(seconds):
                self.now.return_value += timedelta(seconds=seconds)
            pause.side_effect = advance
            df = self.t.get_quotes_df(["NIFTY", "NIFTY 50", "ICICIBANK"])
            pause.assert_called_once_with(2)
        self.assertEqual(df.age_seconds.tolist(), [62, 62, 2])
        self.assertEqual(df.freshness.tolist(), ["stale", "stale", "fresh"])

    def test_validation(self):
        for age in (-1, True, "1", float("nan"), float("inf")):
            with self.assertRaises(ValidationError):
                self.t.get_advanced_quote("NIFTY", max_age_seconds=age)
        self.fetch.assert_not_called()

    def test_depth_without_trade(self):
        self.row.update(ltp=0, best_bid_price="99.95", best_offer_price="100",
                        best_bid_quantity="10", best_offer_quantity=20)
        frame = self.t.get_market_depth("NIFTY", levels=5)
        self.fetch.assert_called_once()
        self.assertEqual(frame.status.tolist(), ["available"] + ["unsupported"] * 4)
        self.assertEqual(frame.spread.iloc[0], .05)
        self.assertEqual(frame.bid_quantity.iloc[0], 10)
        fields = ["bid", "ask", "bid_quantity", "ask_quantity", "spread"]
        self.assertTrue(frame.iloc[1:][fields].isna().all().all())
        self.assertEqual(frame.checked_at.nunique(), 1)

    def test_depth_status(self):
        for bid, ask, status in [(0, "NA", "unavailable"), (100, None, "bid_only"),
                                 (None, 100, "ask_only"), (101, 100, "crossed"),
                                 (100, 101, "partial")]:
            self.row.update(best_bid_price=bid, best_offer_price=ask)
            frame = self.t.get_market_depth("NIFTY")
            self.assertEqual(frame.status.tolist(), [status])
            self.assertEqual(frame.spread.isna().item(), status != "partial")

    def test_depth_validation(self):
        for levels in [True, 0, 6, 2.5, "5"]:
            with self.assertRaises(ValidationError):
                self.t.get_market_depth("NIFTY", levels=levels)
        self.fetch.assert_not_called()
