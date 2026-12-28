from datetime import datetime
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import (BreezeX, api, InvalidContractError, InvalidDateRangeError, InvalidExpiryError,
                     InvalidResponseError, MarketDataUnavailableError)
from breezex.trading_calendar import IST

DAY = "2026-12-22"
CALL = "NIFTY 22 DEC 2026 25300 CE"


class ExpiredHistoryTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.client = BreezeX(api_key="a", api_secret="b", session_token="c",
                              instrument_dir=root, auto_refresh=False)
        self.now = self.enterContext(patch("breezex.trading_calendar._now"))
        self.now.return_value = datetime(2026, 12, 27, tzinfo=IST)
        self.row = dict(stock_code="NIFTY", exchange_code="NFO", product_type="Options",
                        right="Call", strike_price="25300.0", expiry_date="22-DEC-2026",
                        datetime=DAY + " 00:00:00", open=1, high=2, low=1, close=2, volume=4,
                        open_interest=321)
        self.fetch = self.enterContext(patch.object(api, "history", return_value={"data": [self.row]}))

    def load(self, name=CALL, **opts):
        return self.client.get_expired_historical_data(name, "DAY", DAY, DAY, **opts)

    def test_explicit_and_dated_share_verified_cache(self):
        first = self.load(use_cache=True, strict=True)
        second = self.load("NIFTY", expiry=DAY, side="CALL", strike=25300, use_cache=True)
        self.fetch.assert_called_once()
        self.assertEqual(first.attrs["contract"]["right"], "call")
        self.assertEqual(second.open_interest.item(), 321)
        self.assertEqual(second.attrs["history"]["requests"], 0)

    def test_future_without_option_fields(self):
        self.row.update(product_type="Futures", expiry_date="23-NOV-2026",
                        datetime="2026-11-23 09:15:00")
        del self.row["strike_price"], self.row["right"]
        result = self.client.get_expired_historical_data(
            "NIFTY 23 NOV 2026 FUT", 5, "2026-11-23", "2026-11-23")
        self.assertEqual(result.attrs["contract"]["product_type"], "futures")

    def test_reject_mixed_rows_before_write(self):
        for field, value in [("stock_code", "OTHER"), ("exchange_code", "NSE"),
                             ("expiry_date", "29-DEC-2026"), ("right", "Put"),
                             ("strike_price", 25500), ("product_type", "Futures")]:
            self.fetch.return_value = {"data": [self.row, dict(self.row, **{field: value})]}
            with self.assertRaises(InvalidResponseError):
                self.load(use_cache=True)

    def test_ordinary_cache_cannot_bypass_verification(self):
        self.client.get_long_term_historical_data("NIFTY", "NFO", "DAY", DAY, DAY,
                                                  expiry=DAY, side="CE", strike=25300, use_cache=True)
        del self.row["right"]
        with self.assertRaises(InvalidResponseError):
            self.load(use_cache=True)

    def test_invalid_contract(self):
        for expiry in (None, 0, True, "2026-12-29", "bad"):
            with self.assertRaises(InvalidExpiryError):
                self.load("NIFTY", expiry=expiry)
        with self.assertRaises(InvalidExpiryError):
            self.load("NIFTY 22 DEC 25300 CE")
        with self.assertRaises(InvalidContractError):
            self.load(side="CE")
        with self.assertRaises(InvalidContractError):
            self.load("NIFTY", expiry=DAY, strike=25300)
        with self.assertRaises(InvalidDateRangeError):
            self.client.get_expired_historical_data(CALL, "DAY", DAY, "2026-12-23")
        self.fetch.assert_not_called()

    def test_expiry_close(self):
        self.now.return_value = datetime(2026, 12, 22, 15, 29, tzinfo=IST)
        with self.assertRaises(InvalidExpiryError):
            self.load()
        self.now.return_value = datetime(2026, 12, 22, 15, 30, tzinfo=IST)
        self.assertEqual(len(self.load()), 1)

    def test_unavailable(self):
        self.fetch.return_value = {"data": []}
        with self.assertRaises(MarketDataUnavailableError):
            self.load()
