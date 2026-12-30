from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from breezex import BreezeX, ValidationError
from checks.check_option_strategy_oi_buildup import snapshot
from checks.check_strategy_fno import market
from tests.test_advanced_chain import leg


class OIBuildupTests(TestCase):
    def setUp(self):
        self.chain = snapshot()
        self.old = self.chain.copy()
        self.old.attrs["checked_at"] = "2026-12-28T09:30:00+05:30"

    def test_patterns_and_counts(self):
        before = self.chain.copy()
        report = BreezeX.calculate_oi_buildup(self.chain)
        frame = report["strikes"]
        self.assertEqual(frame["CE Buildup"].tolist(), ["LONG_BUILDUP", "SHORT_BUILDUP", "NEUTRAL"])
        self.assertEqual(frame["PE Buildup"].tolist(), ["LONG_UNWINDING", "SHORT_COVERING", "UNAVAILABLE"])
        self.assertEqual(report["put_counts"]["UNAVAILABLE"], 1)
        self.assertEqual(sum(report["call_counts"].values()), 3)
        self.assertEqual(frame["CE Price Change"].tolist(), [5, -10, 0])
        pd.testing.assert_frame_equal(self.chain, before)

    def test_snapshot_alignment_by_contract(self):
        old = self.old.iloc[[2, 0]].copy()
        old.loc[0, "CE LTP"] = 145
        old.loc[0, "CE OI"] = 1200
        report = BreezeX.calculate_oi_buildup(self.chain, previous_chain=old)
        frame = report["strikes"]
        self.assertEqual(report["basis"], "SNAPSHOT")
        self.assertEqual(frame["CE Buildup"].tolist(), ["LONG_UNWINDING", "UNAVAILABLE", "NEUTRAL"])
        self.assertEqual(frame["CE OI Change"].iloc[0], -100)
        self.assertEqual(frame["CE Broker OI Change"].iloc[0], 100)
        self.assertTrue(pd.isna(frame["PE OI Change"].iloc[1]))

    def test_atm_window(self):
        report = BreezeX.calculate_oi_buildup(self.chain.iloc[::-1], 0)
        self.assertEqual(report["strike_count"], 1)
        self.assertEqual(report["strikes"]["Strike Price"].tolist(), [25000])
        self.assertEqual(report["call_counts"]["SHORT_BUILDUP"], 1)

    def test_missing_and_zero_values(self):
        self.chain["CE LTP"] = [0, 90, 60]
        self.chain["CE Change in OI"] = [100, 0, 10]
        self.chain["PE OI"] = [0, None, 600]
        result = BreezeX.calculate_oi_buildup(self.chain)["strikes"]
        self.assertEqual(result["CE Buildup"].tolist(), ["UNAVAILABLE", "NEUTRAL", "NEUTRAL"])
        self.assertEqual(result["PE Buildup"].tolist(), ["LONG_UNWINDING", "UNAVAILABLE", "UNAVAILABLE"])

    def test_invalid_inputs(self):
        for field, value in (("Strike Price", 25000), ("CE OI", -1), ("PE OI", 1.5),
                             ("CE LTP", float("inf")), ("CE Change in OI", 1200)):
            chain = self.chain.copy()
            chain[field] = chain[field].astype(float)
            chain.loc[0, field] = value
            with self.subTest(field=field), self.assertRaises(ValidationError):
                BreezeX.calculate_oi_buildup(chain)
        with self.assertRaises(ValidationError):
            BreezeX.calculate_oi_buildup(self.chain.drop(columns="CE Previous Close"))

    def test_snapshot_mismatches(self):
        for key, value in (("stock_code", "OTHER"), ("expiry", "2027-01-05"), ("checked_at", None),
                           ("checked_at", self.chain.attrs["checked_at"]), ("checked_at", "2026-12-29")):
            old = self.old.copy()
            old.attrs[key] = value
            with self.subTest(key=key), self.assertRaises(ValidationError):
                BreezeX.calculate_oi_buildup(self.chain, previous_chain=old)

    def test_single_fetch_and_prevalidation(self):
        with market() as (_, client, _, _), patch.object(client, "get_advanced_option_chain",
                return_value=(25000, self.chain)) as fetch:
            with self.assertRaises(ValidationError):
                client.get_oi_buildup("NIFTY", num_strikes=-1)
            fetch.assert_not_called()
            result = client.get_oi_buildup("NIFTY", num_strikes=0, previous_chain=self.old)
            fetch.assert_called_once_with("NIFTY", "INDEX", 0)
            self.assertEqual(result["put_counts"]["NEUTRAL"], 1)

    def test_broker_field_normalization(self):
        data = [{"data": [dict(leg(25000, side), previous_close=price)]}
                for side, price in (("Call", "10.1"), ("Put", "10.3"))]
        with market() as (_, client, _, _), patch.object(client, "_call", side_effect=data), patch.object(
                client, "get_ltp_data", return_value={"NIFTY": 25000}):
            result = client.get_oi_buildup("NIFTY", expiry="2026-12-29")["strikes"]
            self.assertEqual(result["CE Price Change"].iloc[0], .1)
            self.assertEqual(result["PE Buildup"].iloc[0], "LONG_UNWINDING")
