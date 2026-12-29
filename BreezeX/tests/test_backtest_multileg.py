from decimal import Decimal
from unittest import TestCase

import pandas as pd

from breezex import BacktestEngine, ValidationError


def bars(prices):
    return pd.DataFrame(dict(timestamp=pd.date_range("2026-01-27 15:26", periods=4, freq="min"),
                             open=prices, high=prices, low=prices, close=prices))


def legs():
    return {
        "call": dict(data=bars([9, 10, 13, 15]), instrument="CE", strike=100, direction="LONG"),
        "put": dict(data=bars([4, 5, 4, 2]), instrument="PE", strike=100, direction="LONG"),
    }


def engine(**kwargs):
    bt = BacktestEngine(mode="POSITIONAL", **kwargs)
    bt.set_entry_conditions(("call_close", "==", 9))
    return bt


def simulate(bt, basket=None, **kwargs):
    return bt.run_multileg_backtest(legs() if basket is None else basket, symbol="DEMO",
                                    expiry="2026-01-27", lot_size=25, **kwargs)


class BasketTests(TestCase):
    def test_straddle(self):
        r = simulate(engine(brokerage=1))
        self.assertEqual(r.NET_PNL.iloc[-1], 46)
        self.assertEqual(r.EQUITY.iloc[2], 100048)
        self.assertEqual(r.EXIT_REASON.iloc[-1], "EXPIRY")
        self.assertEqual(r.attrs["costs"]["net_pnl"], 46)
        self.assertEqual(len({o["order_id"] for o in r.attrs["trades"]}), 4)
        self.assertEqual(r.call_pnl.iloc[-1] + r.put_pnl.iloc[-1], 46)

    def test_condor(self):
        basket = legs()
        basket["call"]["strike"] = 110
        basket["put"]["strike"] = 90
        basket["inner_call"] = dict(basket["call"], direction="SHORT", strike=105, margin_per_lot=700)
        basket["inner_put"] = dict(basket["put"], direction="SHORT", strike=95, margin_per_lot=700)
        r = simulate(engine(brokerage=1), basket)
        self.assertEqual(r.MARGIN_USED.iloc[1], 1775)
        self.assertEqual(len(r.attrs["trades"]), 8)
        self.assertEqual(r.NET_PNL.iloc[-1], -8)

    def test_ratio_and_slippage(self):
        basket = legs()
        basket["call"]["lots"] = 2
        r = simulate(engine(slippage=1), basket)
        self.assertEqual(r.call_qty.iloc[1], 50)
        self.assertEqual(r.attrs["costs"]["slippage_cost"], Decimal("14.25"))
        self.assertEqual(r.NET_PNL.iloc[-1], Decimal("160.75"))

    def test_capital_includes_all_entry_charges(self):
        r = simulate(engine(initial_capital=376, brokerage=1))
        self.assertEqual(r.attrs["trades"], [])
        self.assertEqual([o["status"] for o in r.attrs["orders"]], ["REJECTED"] * 2)
        self.assertEqual(r.EQUITY.iloc[-1], 376)
        self.assertEqual(len(simulate(engine(initial_capital=377, brokerage=1)).attrs["trades"]), 4)

    def test_target_next_open(self):
        r = simulate(engine(), target=50)
        self.assertEqual(r.EXIT_REASON.iloc[-1], "BASKET_TARGET")
        self.assertEqual(r.attrs["trades"][-1]["fill_phase"], "OPEN")

    def test_stop_gap(self):
        basket = legs()
        for leg in basket.values():
            leg.update(direction="SHORT", margin_per_lot=500)
        basket["call"]["data"] = bars([9, 10, 13, 20])
        r = simulate(engine(), basket, stop_loss=50)
        self.assertEqual(r.EXIT_REASON.iloc[-1], "BASKET_STOPLOSS")
        self.assertEqual(r.NET_PNL.iloc[-1], -175)

    def test_signal_source(self):
        bt = engine()
        bt.set_exit_conditions(("close", "==", 200))
        r = simulate(bt, signal_data=bars([199, 200, 201, 202]))
        self.assertEqual(r.EXIT_REASON.iloc[2], "SIGNAL")
        self.assertEqual(r.NET_PNL.iloc[-1], 50)

    def test_misaligned(self):
        basket = legs()
        basket["put"]["data"] = basket["put"]["data"].drop(index=1)
        with self.assertRaises(ValidationError):
            simulate(engine(), basket, strict=False)

    def test_bad_legs(self):
        for changes in [dict(instrument="FUT"), dict(instrument="CE"), dict(direction="SHORT"),
                        dict(lots=False), dict(strike=0), dict(expiry="2026-02-03")]:
            basket = legs()
            basket["put"].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                simulate(engine(), basket)
        with self.assertRaises(ValidationError):
            simulate(engine(), {"call": legs()["call"]})

    def test_warmup_and_session(self):
        self.assertEqual(simulate(engine(), warmup_bars=1).attrs["trades"], [])
        bt = engine()
        bt.set_trading_session(entry_start="15:28")
        self.assertEqual(simulate(bt).attrs["trades"], [])
        bt.set_trading_session(max_holding_bars=1)
        self.assertEqual(simulate(bt).EXIT_REASON.iloc[1], "MAX_HOLDING_BARS")

    def test_snapshot_and_callback(self):
        bt = engine()
        bt.prepare_backtest_data(bars([1, 2, 3, 4]))
        sizes = []
        def signal(history):
            sizes.append(len(history))
            return "BUY" if history.put_close.iloc[-1] == 4 else "HOLD"
        bt.register_strategy("both", signal)
        simulate(bt)
        self.assertEqual(sizes, [1, 2, 3, 4])
        self.assertIsNone(bt.get_backtest_contract())
        bt.register_strategy("original", lambda history: "HOLD")
        self.assertEqual(bt.replay_candles().step().close, 1)

    def test_shared_balance_after_loss(self):
        bt = engine(initial_capital=375)
        bt.set_exit_conditions(("call_close", "==", 10))
        basket = legs()
        basket["call"]["data"] = bars([9, 10, 9, 15])
        # Entry and exit must not conflict on the second candle.
        bt.set_entry_conditions(("call_close", "==", 9))
        r = simulate(bt, basket)
        self.assertEqual(r.NET_PNL.iloc[-1], -50)
        self.assertEqual(r.attrs["capital"]["balance"], 325)
        self.assertEqual(len(r.attrs["trades"]), 4)
        self.assertEqual(sum(o["status"] == "REJECTED" for o in r.attrs["orders"]), 2)

    def test_early_intraday_squareoff(self):
        bt = engine()
        bt.configure_backtest(mode="INTRADAY")
        bt.set_trading_session(squareoff_time="15:29")
        r = simulate(bt)
        self.assertEqual(r.EXIT_REASON.iloc[2], "SQUARE_OFF")
        self.assertEqual(r.NET_PNL.iloc[-1], 50)
        self.assertEqual(r.MARGIN_USED.iloc[2], 0)
