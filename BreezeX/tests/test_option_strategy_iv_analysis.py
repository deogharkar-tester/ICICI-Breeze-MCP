from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from breezex import BreezeX, MarketDataUnavailableError, OptionStrategyEngine, ValidationError
from checks.check_option_strategy_iv_analysis import snapshot
from checks.check_strategy_fno import market


class IVAnalysisTests(TestCase):
    def setUp(self):
        self.near = snapshot()
        self.far = snapshot("2027-01-05", .22)

    def test_skew_units_and_input_preservation(self):
        before = self.near.copy()
        report = OptionStrategyEngine.calculate_iv_skew(self.near)
        self.assertAlmostEqual(report["risk_reversal"], -.06)
        self.assertAlmostEqual(report["put_call_skew"], .06)
        self.assertAlmostEqual(report["butterfly"], .01)
        self.assertEqual(report["put"]["strike"], 93)
        self.assertEqual(report["call"]["strike"], 108)
        self.assertLess(report["put"]["delta"], 0)
        self.assertAlmostEqual(report["strikes"]["CE vs ATM"].iloc[-1], -.02)
        pd.testing.assert_frame_equal(before, self.near)
        self.assertEqual(before.attrs, self.near.attrs)

    def test_unavailable_wings(self):
        with self.assertRaises(MarketDataUnavailableError):
            BreezeX.calculate_iv_skew(self.near, tolerance=.001)
        for value in (None, 0):
            frame = self.near.copy()
            frame.loc[0, "PE IV"] = value
            with self.assertRaises(MarketDataUnavailableError):
                BreezeX.calculate_iv_skew(frame)

    def test_bad_snapshot(self):
        for column, value in (("Strike Price", 100), ("CE IV", -.1), ("PE IV", float("inf"))):
            frame = self.near.copy()
            frame.loc[0, column] = value
            with self.assertRaises(ValidationError):
                BreezeX.calculate_iv_skew(frame)
        self.near.loc[1, "CE IV"] = None
        with self.assertRaises(MarketDataUnavailableError):
            BreezeX.calculate_iv_term_structure([self.near, self.far])

    def test_term_order_and_shapes(self):
        for iv, expected in ((.22, "RISING"), (.20, "FLAT"), (.16, "FALLING")):
            report = BreezeX.calculate_iv_term_structure([snapshot("2027-01-05", iv), self.near])
            self.assertEqual(report["shape"], expected)
            self.assertAlmostEqual(report["far_minus_near_iv"], iv-.2)
            self.assertEqual(report["curve"]["expiry"].tolist(), ["2026-12-29", "2027-01-05"])
            self.assertAlmostEqual(report["curve"]["change_iv"].iloc[1], iv-.2)
        mixed = BreezeX.calculate_iv_term_structure([self.far, snapshot("2027-01-12", .21), self.near])
        self.assertEqual(mixed["shape"], "MIXED")

    def test_mixed_or_stale_chains(self):
        for key, value in (("stock_code", "OTHER"), ("is_index", False), ("expiry", "2026-12-29"),
                           ("as_of", "2026-09-29T09:31:01")):
            frame = self.far.copy()
            frame.attrs[key] = value
            with self.subTest(key=key), self.assertRaises(ValidationError):
                BreezeX.calculate_iv_term_structure([self.near, frame])
        self.far.attrs["as_of"] = "2026-09-29T09:31:00"
        report = BreezeX.calculate_iv_term_structure([self.far, self.near])
        self.assertEqual(report["snapshot_seconds"], 60)

    def test_chain_pipeline(self):
        raw = pd.DataFrame({"Strike Price": [93, 100, 108], "CE LTP": [10, 5, 1.5],
                            "PE LTP": [1.8, 4, 9]})
        raw.attrs.update(self.near.attrs, checked_at=self.near.attrs["as_of"])
        chain = BreezeX.calculate_iv_chain(raw, risk_free_rate=.06)
        result = BreezeX.calculate_iv_skew(chain, tolerance=.2)
        self.assertAlmostEqual(result["atm_iv"], chain.attrs["atm_iv"])
        self.assertAlmostEqual(result["risk_reversal"], chain["CE IV"].iloc[2] - chain["PE IV"].iloc[0])

    def test_client_calls(self):
        with market() as (_, client, _, _), patch.object(client, "get_iv_chain",
                side_effect=[self.near, self.near, self.far]) as fetch:
            self.assertAlmostEqual(client.get_iv_skew("EXAMPLE", risk_free_rate=.06)["risk_reversal"], -.06)
            result = client.get_iv_term_structure("EXAMPLE", risk_free_rate=.06)
            self.assertEqual(result["shape"], "RISING")
            self.assertEqual([c.args[2:] for c in fetch.call_args_list], [(0, None), (0, 0), (1, 0)])

    def test_reject_settings_before_fetch(self):
        with market() as (_, client, _, _), patch.object(client, "get_iv_chain") as fetch:
            for kwargs in (dict(target_delta=0), dict(target_delta=.6), dict(tolerance=-.1)):
                with self.assertRaises(ValidationError):
                    client.get_iv_skew("EXAMPLE", risk_free_rate=.06, **kwargs)
            for kwargs in (dict(expiries=[0]), dict(expiries=[1, 1]), dict(expiries=[0, False]),
                           dict(expiries=[0, "bad"]), dict(max_snapshot_seconds=-1)):
                with self.assertRaises(ValidationError):
                    client.get_iv_term_structure("EXAMPLE", risk_free_rate=.06, **kwargs)
            fetch.assert_not_called()
