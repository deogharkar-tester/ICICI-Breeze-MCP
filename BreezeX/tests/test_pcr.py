from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import pandas as pd
from breezex import BreezeX, ValidationError


class PCRTests(TestCase):
    def setUp(self):
        self.chain = pd.DataFrame([
            [120, "paired", 0, 10, 2, 0],
            [100, "paired", 10, 20, 0, 1],
            [110, "paired", 30, 10, None, 9],
            [90, "call_only", 500, None, 1, None],
        ], columns=["Strike Price", "Status", "CE OI", "PE OI", "CE Volume", "PE Volume"])
        self.chain.attrs.update(atm=110, spot=109, expiry="2026-12-29")

    def test_totals_and_independent_coverage(self):
        result = BreezeX.calculate_pcr(self.chain)
        self.assertEqual((result["oi_pcr"], result["volume_pcr"]), (1, .5))
        self.assertEqual((result["oi_strikes"], result["volume_strikes"]), (3, 2))
        rows = result["strikes"]
        self.assertTrue(pd.isna(rows.loc[3, "OI PCR"]))
        self.assertEqual(rows.loc[3, "Volume PCR"], 0)
        self.assertEqual(rows.loc[1, "OI PCR"], 2)
        self.assertEqual(rows.loc[2, "OI PCR"], 1/3)
        self.assertNotIn("OI PCR", self.chain)
        self.assertEqual(self.chain.iloc[0]["Strike Price"], 120)

    def test_windows(self):
        result = BreezeX.calculate_pcr(self.chain, 0)
        self.assertEqual(result["strike_count"], 1)
        self.assertEqual(result["oi_pcr"], 1/3)
        self.assertIsNone(result["volume_pcr"])
        self.assertIsNone(result["put_volume"])
        self.assertEqual(BreezeX.calculate_pcr(self.chain, 1)["strike_count"], 3)

    def test_zero_denominator_and_missing(self):
        self.chain["CE OI"] = 0
        self.chain["PE Volume"] = None
        result = BreezeX.calculate_pcr(self.chain)
        self.assertEqual(result["call_oi"], 0)
        self.assertIsNone(result["oi_pcr"])
        self.assertIsNone(result["volume_pcr"])
        self.assertTrue(result["strikes"]["Volume PCR"].isna().all())

    def test_one_snapshot(self):
        client = BreezeX(api_key="a", api_secret="b", session_token="c", auto_refresh=False,
                         instrument_dir=self.enterContext(TemporaryDirectory()))
        with patch.object(client, "get_advanced_option_chain", return_value=(110, self.chain)) as fetch:
            for radius in (-1, True, 1.1):
                with self.assertRaises(ValidationError):
                    client.get_pcr("NIFTY", num_strikes=radius)
            self.assertEqual(client.get_pcr("NIFTY", expiry=1, num_strikes=1)["atm"], 110)
            fetch.assert_called_once_with("NIFTY", "INDEX", 1)

    def test_invalid_input(self):
        for bad in (None, self.chain.iloc[:0], self.chain.drop(columns="CE OI"),
                    self.chain.assign(**{"Strike Price": 100}), self.chain.assign(**{"PE OI": -1})):
            with self.assertRaises(ValidationError):
                BreezeX.calculate_pcr(bad)
