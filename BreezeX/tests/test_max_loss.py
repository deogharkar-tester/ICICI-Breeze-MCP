from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, MarketDataUnavailableError, ValidationError, api
from breezex.trading_calendar import IST


class LossTests(TestCase):
    def setUp(self):
        from checks._fixtures import fixture
        self.root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.clock = self.enterContext(patch("breezex.trading_calendar._now",
                                            return_value=datetime(2026, 12, 28, 10, tzinfo=IST)))
        self.enterContext(patch.object(api, "fetch", side_effect=AssertionError("Network")))
        self.submit = self.enterContext(patch("breezex.placement.submit", return_value="ORDER1"))
        self.t = self.new()

    def new(self, path=None):
        return BreezeX(api_key="a", api_secret="b", session_token="c",
                       instrument_dir=self.root, capital_db=path)

    def buy(self, qty=5, price=100, **kwargs):
        live = self.t.get_trading_mode() == "LIVE"
        return self.t.place_order("RELIANCE", exchange="NSE", transaction_type="BUY", quantity=qty,
                                  order_type="LIMIT", price=price, confirm_live=live,
                                  paper_price=None if live else 100, **kwargs)

    def test_disabled_and_invalid(self):
        self.assertIsNone(self.t.check_max_loss()["max_loss"])
        for bad in (0, False, None, -1, 0.001, "NaN", "inf"):
            with self.assertRaises(ValidationError):
                self.t.set_max_loss(bad)
        with self.assertRaises(ValidationError):
            self.t.set_max_loss(100, mode="invalid")
        self.assertEqual(self.t.set_max_loss("12.34"), 12.34)
        self.assertEqual(self.t.check_max_loss()["pnl"], 0)

    def test_exact_open_breach_and_exit(self):
        self.t.set_max_loss(10)
        key = self.buy(idempotency_key="first")
        with patch.object(self.t, "get_cached_ltp_data", return_value={"RELIANCE": 98}):
            with self.assertRaisesRegex(ValidationError, "Daily maximum"):
                self.buy(1)
        self.assertEqual(self.buy(idempotency_key="first"), key)
        self.t.set_max_loss(1000)
        with self.assertRaisesRegex(ValidationError, "Daily maximum"):
            self.buy(1)
        self.t.exit_position("RELIANCE", price=99, paper_price=99)
        self.assertTrue(self.t.check_max_loss()["blocked"])
        self.assertEqual(self.t.get_net_quantity("RELIANCE"), 0)

    def test_realized_rollover(self):
        self.t.set_max_loss(5)
        self.buy()
        self.t.exit_position("RELIANCE", price=99, paper_price=99)
        self.assertTrue(self.t.check_max_loss()["blocked"])
        self.clock.return_value += timedelta(days=1)
        status = self.t.check_max_loss()
        self.assertEqual((status["blocked"], status["max_loss"], status["pnl"]), (False, 5, 0))

    def test_missing_marks_fail_closed_without_latching(self):
        self.t.set_max_loss(10)
        self.buy()
        with self.assertRaises(MarketDataUnavailableError):
            self.buy(1)
        with patch.object(self.t, "get_cached_ltp_data", return_value={"RELIANCE": 98.1}):
            self.assertFalse(self.t.check_max_loss()["blocked"])
            self.buy(1)

    def test_pending_modify_blocked_cancel_allowed(self):
        self.t.set_max_loss(10)
        key = self.buy(1, 90)
        self.buy()
        with patch.object(self.t, "get_cached_ltp_data", return_value={"RELIANCE": 97}):
            with self.assertRaisesRegex(ValidationError, "Daily maximum"):
                self.t.modify_order(key, price=99, paper_price=100)
        self.t.cancel_order(key)
        self.assertEqual(self.t.get_order_status(key), "CANCELLED")

    def test_persistent_lock_and_mode_separation(self):
        path = Path(self.root) / "ledger.db"
        self.t = self.new(path)
        self.t.set_max_loss(5)
        self.buy()
        self.t.exit_position("RELIANCE", price=99, paper_price=99)
        self.assertTrue(self.t.check_max_loss()["blocked"])
        other = self.new(path)
        self.assertTrue(other.check_max_loss()["blocked"])
        self.assertIsNone(other.check_max_loss(mode="LIVE")["max_loss"])

    def test_carry(self):
        self.t.set_max_loss(5)
        self.buy()
        self.clock.return_value += timedelta(days=1)
        with self.assertRaisesRegex(ValidationError, "flat start"):
            self.t.check_max_loss()

    def test_live_no_write_on_loss(self):
        self.t.set_max_loss(10, mode="LIVE")
        self.t.set_trading_mode("LIVE", confirm_live=True)
        self.t._session.token = "issued"
        with patch("breezex.loss_guard.live_realized", return_value=({("RELIANCE", "NSE"): -10}, {})):
            with self.assertRaisesRegex(ValidationError, "Daily maximum"):
                self.buy()
        self.submit.assert_not_called()
        self.assertTrue(self.t.check_max_loss()["blocked"])
        self.assertFalse(self.t.check_max_loss(mode="PAPER")["blocked"])

    def test_live_reconciliation(self):
        self.t.set_max_loss(10, mode="LIVE")
        carry = dict(exchange_code="NSE", stock_code="RELIND", quantity="1", product_type="Cash", action="Buy")
        with patch.object(api, "query", side_effect=[{"data": []}, {"data": []}, {"data": [carry]}]):
            with self.assertRaisesRegex(ValidationError, "intraday"):
                self.t.check_max_loss(mode="LIVE")
        self.submit.assert_not_called()

    def test_partial_exit_combines_closed_and_open(self):
        self.t.set_max_loss(10)
        self.buy()
        self.t.exit_position("RELIANCE", quantity=2, price=98, paper_price=98)
        with patch.object(self.t, "get_cached_ltp_data", return_value={"RELIANCE": 98}):
            status = self.t.check_max_loss()
        self.assertEqual(status["pnl"], -10)
        self.assertTrue(status["blocked"])

    def test_expired_live_snapshot_blocks_submission(self):
        self.t.set_max_loss(15, mode="LIVE")
        self.t.set_trading_mode("LIVE", confirm_live=True)
        self.t._session.token = "issued"
        with (patch("breezex.loss_guard.live_realized", return_value=({}, {})),
              patch("breezex.loss_guard.monotonic", side_effect=[10, 16])):
            with self.assertRaisesRegex(ValidationError, "expired"):
                self.buy()
        self.submit.assert_not_called()

    def test_live_flat_allows_submission(self):
        self.t.set_max_loss(15, mode="LIVE")
        self.t.set_trading_mode("LIVE", confirm_live=True)
        self.t._session.token = "issued"
        with patch.object(api, "query", side_effect=[{"data": []}, {"data": []}, {"data": []}]):
            self.assertEqual(self.buy(), "ORDER1")
        self.submit.assert_called_once()
