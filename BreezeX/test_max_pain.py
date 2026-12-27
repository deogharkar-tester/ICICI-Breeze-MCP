from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import pandas as pd
from breezex import BreezeX, MarketDataUnavailableError, ValidationError


class MaxPainTests(TestCase):
    def setUp(self):
        self.chain = pd.DataFrame({"Strike Price": [110, 100, 105], "Status": ["paired"]*3,
                                   "CE OI": [0, 2, 5], "PE OI": [3, 0, 4]})
        self.chain.attrs.update(atm=100, expiry="2026-12-29", returned_strikes=3)

    def test_payouts(self):
        result = BreezeX.calculate_max_pain(self.chain)
        self.assertEqual(result["max_pain"], 105)
        self.assertEqual(result["min_payout"], 25)
        self.assertEqual(result["payouts"].values.tolist(), [
            [100, 0, 50, 50], [105, 10, 15, 25], [110, 45, 0, 45]])
        self.assertEqual(self.chain.iloc[0]["Strike Price"], 110)

    def test_decimal_tie(self):
        self.chain["Strike Price"] = [1.3, 1.1, 1.2]
        self.chain["CE OI"] = [0, 2, 0]
        self.chain["PE OI"] = [2, 0, 0]
        result = BreezeX.calculate_max_pain(self.chain)
        self.assertEqual(result["tied_strikes"], [1.1, 1.2, 1.3])
        self.assertEqual(result["max_pain"], 1.1)

    def test_incomplete(self):
        for frame in (self.chain.iloc[:2], self.chain.assign(Status=["paired", "paired", "call_only"]),
                      self.chain.assign(**{"PE OI": [3, 0, None]})):
            with self.assertRaises(MarketDataUnavailableError):
                BreezeX.calculate_max_pain(frame)
            report = BreezeX.calculate_max_pain(frame, allow_partial=True)
            self.assertTrue(report["partial"])
            self.assertEqual(report["strike_count"], 2)

    def test_no_information(self):
        with self.assertRaises(MarketDataUnavailableError):
            BreezeX.calculate_max_pain(self.chain.iloc[:1], allow_partial=True)
        self.chain[["CE OI", "PE OI"]] = 0
        with self.assertRaises(MarketDataUnavailableError):
            BreezeX.calculate_max_pain(self.chain)

    def test_invalid_inputs(self):
        for bad in (None, self.chain.assign(**{"Strike Price": 100}),
                    self.chain.assign(**{"CE OI": -1}), self.chain.assign(**{"PE OI": 1.5})):
            with self.assertRaises(ValidationError):
                BreezeX.calculate_max_pain(bad)

    def test_one_snapshot(self):
        client = BreezeX(api_key="a", api_secret="b", session_token="c", auto_refresh=False,
                         instrument_dir=self.enterContext(TemporaryDirectory()))
        with patch.object(client, "get_advanced_option_chain", return_value=(100, self.chain)) as fetch:
            with self.assertRaises(ValidationError):
                client.get_max_pain("NIFTY", allow_partial=1)
            self.assertEqual(client.get_max_pain("NIFTY", expiry=1)["max_pain"], 105)
            fetch.assert_called_once_with("NIFTY", "INDEX", 1)
