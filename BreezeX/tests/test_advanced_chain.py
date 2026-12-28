from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import (BreezeX, api, InvalidContractError, InvalidResponseError,
                     MarketDataUnavailableError)


def leg(strike, side="Call"):
    return dict(stock_code="NIFTY", exchange_code="NFO", product_type="Options",
                expiry_date="29-Dec-2026", strike_price=strike, right=side, open_interest="0",
                chnge_oi="-10", total_quantity_traded="42", best_bid_price="10.1",
                best_offer_price="10.3", ltt="24-Dec-2026 15:44:59", ltp="10.2")


class AdvancedChainTests(TestCase):
    def setUp(self):
        self.t = BreezeX(api_key="a", api_secret="b", session_token="c", auto_refresh=False,
                         instrument_dir=self.enterContext(TemporaryDirectory()),
                         expiries={"NIFTY": ["2026-12-29"]})
        self.fetch = self.enterContext(patch.object(api, "option_chain"))
        self.spot = self.enterContext(patch.object(self.t, "get_ltp_data", return_value={"NIFTY": 105}))
        self.calls = [leg(110), leg(100)]
        self.puts = [leg(120, "Put"), leg(110, "Put")]
        self.fetch.side_effect = [{"data": self.calls}, {"data": self.puts}]

    def test_alignment_and_fields(self):
        atm, df = self.t.get_advanced_option_chain("NIFTY")
        self.assertEqual(atm, 100)
        self.assertEqual(df.Status.tolist(), ["call_only", "paired", "put_only"])
        self.assertEqual(df.attrs["expiry"], "2026-12-29")
        self.assertEqual(df.attrs["returned_strikes"], 3)
        self.assertTrue(df["PE OI"].isna().iloc[0])
        self.assertEqual(df["CE OI"].iloc[0], 0)
        self.assertEqual(df["CE Change in OI"].iloc[1], -10)
        self.assertEqual(df["PE Spread"].iloc[1], .2)
        self.assertEqual(str(df["PE LTT"].iloc[1].tzinfo), "Asia/Kolkata")
        self.assertEqual(self.fetch.call_count, 2)
        self.spot.assert_called_once()

    def test_window(self):
        self.spot.return_value = {"NIFTY": 109}
        self.calls[0].update(ltp=0, chnge_oi="NA", best_bid_price=0)
        atm, df = self.t.get_advanced_option_chain("NIFTY", num_strikes=0)
        self.assertEqual(df["Strike Price"].tolist(), [110])
        self.assertTrue(df[["CE LTP", "CE Change in OI", "CE Spread"]].isna().all().all())

    def test_mismatches(self):
        for key, value in [("right", "Put"), ("expiry_date", "22-Dec-2026"),
                           ("stock_code", "OTHER"), ("exchange_code", "NSE"),
                           ("product_type", "Futures"), ("strike_price", True),
                           ("strike_price", 100)]:
            self.fetch.side_effect = [{"data": [dict(leg(110), **{key: value}), leg(100)]}]
            with self.assertRaises(InvalidResponseError):
                self.t.get_advanced_option_chain("NIFTY")
        self.spot.assert_not_called()

    def test_invalid_window_and_empty_side(self):
        for value in (-1, True, 0.5):
            with self.assertRaises(InvalidContractError):
                self.t.get_advanced_option_chain("NIFTY", num_strikes=value)
        self.fetch.assert_not_called()
        self.puts.clear()
        with self.assertRaises(MarketDataUnavailableError):
            self.t.get_advanced_option_chain("NIFTY")
