from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, OptionStrategyEngine, ValidationError
from breezex.instrument_frame import _frame
from checks.check_strategy_fno import market


class SyntheticFuturesTests(TestCase):
    def setUp(self):
        _, self.client, _, _ = self.enterContext(market())
        self.engine = OptionStrategyEngine()

    def test_defaults_and_shortcut(self):
        plan = self.engine.synthetic_futures(" nifty ")
        self.assertEqual(plan.name, "NIFTY Long Synthetic Futures")
        self.assertEqual(plan.to_dict()["strategy_type"], "SYNTHETIC_FUTURES")
        self.assertEqual(plan, BreezeX.synthetic_futures("NIFTY", direction="long"))
        self.assertEqual([leg.direction for leg in plan.legs], ["LONG", "SHORT"])

    def test_fixed_multiple_lots(self):
        plan = self.engine.synthetic_futures("NIFTY", direction="short", lots=2, strike=25050)
        rows = plan.resolve_legs(self.client)
        self.assertEqual([(r["instrument"], r["units"]) for r in rows.values()], [("PE", 130), ("CE", -130)])
        self.client.get_cached_tick.assert_not_called()

    def test_common_atm_and_missing_contracts(self):
        plan = self.engine.synthetic_futures("NIFTY")
        frame = _frame(self.client._instrument_dir).copy()
        partial = frame[~((frame.option_type == "PE") & (frame.strike_price == 25000))]
        with patch("breezex.option_selection._frame", return_value=partial):
            fixed = plan.pin_contracts(self.client, spot_price=25000)
            self.assertEqual([leg.strike for leg in fixed.legs], [24950, 24950])
        frame.loc[frame.option_type == "PE", "lot_size"] = 15
        with patch("breezex.option_selection._frame", return_value=frame):
            with self.assertRaisesRegex(ValidationError, "lot sizes"):
                plan.resolve_legs(self.client, spot_price=25000)
        with self.assertRaisesRegex(ValidationError, "shared"):
            self.engine.synthetic_futures("NIFTY", expiry=1).resolve_legs(self.client, spot_price=25000)

    def test_invalid_inputs_and_edits(self):
        for args in (dict(direction="BUY"), dict(strike="OTM"), dict(lots=0), dict(mode="LIVE")):
            with self.assertRaises(ValidationError):
                self.engine.synthetic_futures("NIFTY", **args)
        plan = self.engine.synthetic_futures("NIFTY", strike=25000)
        for edit in (dict(direction="LONG"), dict(strike=25050), dict(expiry=1), dict(lots=2),
                     dict(instrument="CE")):
            with self.assertRaises(ValidationError):
                plan.update_leg("put", **edit)
        with self.assertRaises(ValidationError):
            plan.remove_leg("call")

    def test_payoff_margin_and_costs(self):
        for direction, sign, short, margin in (("LONG", 1, "put", 26500), ("SHORT", -1, "call", 25200)):
            plan = self.engine.synthetic_futures("NIFTY", strike=25000, direction=direction)
            rows = plan.resolve_legs(self.client)
            prices = {rows["call"]["symbol"]: 100, rows["put"]["symbol"]: 80}
            report = plan.get_expiry_payoff(self.client, premiums=prices, total_costs=65)
            self.assertEqual(report["synthetic_entry_price"], 25020)
            self.assertEqual(report["net_premium"], -sign * 1300)
            self.assertEqual(report["breakevens"], [25020 + sign])
            self.assertEqual(report["tail_slope"], sign * 65)
            extrema = (Decimal("Infinity"), 25021 * 65) if sign > 0 else (25019 * 65, Decimal("Infinity"))
            self.assertEqual((report["max_profit"], report["max_loss"]), extrema)
            self.assertEqual(plan.get_margin(self.client, premiums=prices, margin_per_lot={short: 20000}), margin)
            self.assertIn(plan.name, plan.plot_payoff(self.client, premiums=prices))

    def test_put_more_expensive_than_call(self):
        plan = self.engine.synthetic_futures("NIFTY", strike=25000, lots=3)
        rows = plan.resolve_legs(self.client)
        prices = {rows["call"]["symbol"]: 70, rows["put"]["symbol"]: 80}
        report = plan.get_expiry_payoff(self.client, premiums=prices)
        self.assertEqual(report["synthetic_entry_price"], 24990)
        self.assertEqual(report["net_premium"], 1950)

    def test_paper_round_trips(self):
        for direction, bought, sold in (("LONG", "call", "put"), ("SHORT", "put", "call")):
            with market() as (bot, client, prices, poll):
                plan = self.engine.synthetic_futures("NIFTY", direction=direction, expiry="CURRENT_WEEK")
                with self.assertRaises(ValidationError):
                    plan.to_automation_kwargs()
                fixed = plan.pin_contracts(client, spot_price=25000)
                bot.set_multileg_execution("trend", client, **fixed.to_automation_kwargs())
                prices.update({r["symbol"]: 50 for r in fixed.resolve_legs(client).values()})
                bot.start()
                for minute, spot in enumerate((25050, 24950)):
                    event = poll(minute, spot)["execution"]
                    self.assertEqual(event["status"], "FILLED")
                    self.assertEqual(event["action"], ("ENTRY", "EXIT")[minute])
                    self.assertEqual(event["legs"][bought]["side"], "SELL" if minute else "BUY")
                    self.assertEqual(event["legs"][sold]["side"], "BUY" if minute else "SELL")
