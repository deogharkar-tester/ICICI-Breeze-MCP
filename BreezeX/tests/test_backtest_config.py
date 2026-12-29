from dataclasses import FrozenInstanceError
from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from breezex import BacktestConfig, BacktestEngine, BreezeX, ValidationError


class BacktestConfigTests(TestCase):
    def test_offline_defaults(self):
        with patch("socket.socket.connect", side_effect=AssertionError("Network access")), \
             patch.object(BreezeX, "__init__", side_effect=AssertionError("Broker client")):
            bt = BacktestEngine()
            self.assertEqual(bt.get_backtest_config(), dict(initial_capital=100000,
                             mode="INTRADAY", brokerage=0, slippage=0))
            self.assertEqual(bt.cash, 100000)
            self.assertFalse(hasattr(bt, "place_order"))
            self.assertFalse(hasattr(bt, "ws_connect"))
            self.assertEqual(bt.ema(pd.DataFrame({"close": [10, 12]}), 2).iloc[-1], 11)

    def test_decimal_and_normalization(self):
        bt = BacktestEngine("12500.01", mode=" positional ", brokerage=Decimal("10.75"), slippage=.05)
        config = bt.get_backtest_config()
        self.assertEqual(config["mode"], "POSITIONAL")
        self.assertIsInstance(bt.cash, Decimal)
        self.assertEqual(bt.cash, Decimal("12500.01"))
        self.assertEqual(config["slippage"], Decimal("0.05"))
        self.assertEqual(config["brokerage"], Decimal("10.75"))
        with self.assertRaises(AttributeError):
            bt.cash = 0
        with self.assertRaises(FrozenInstanceError):
            BacktestConfig().mode = "LIVE"

    def test_invalid_inputs(self):
        for name, values in {
            "mode": ["LIVE", "PAPER", None, True, ""],
            "initial_capital": [0, -1, True, "abc", float("inf"), None],
            "brokerage": [-1, False, Decimal("NaN"), "Infinity"],
            "slippage": [-0.01, True, 100, 101, float("nan")],
        }.items():
            for value in values:
                with self.subTest(field=name, value=value), self.assertRaises(ValidationError):
                    BacktestEngine(**{name: value})

    def test_rejected_update_is_atomic(self):
        bt = BacktestEngine(25000)
        bt.sma(pd.DataFrame({"close": [1, 2]}), 2)
        original = bt.get_backtest_config()
        for changes in (dict(initial_capital=500, slippage=-1), dict(mode="LIVE"), dict(unknown=12)):
            with self.assertRaises(ValidationError):
                bt.configure_backtest(**changes)
        with self.assertRaises(ValidationError):
            bt.reset_backtest(restore_initial=1)
        self.assertEqual(bt.get_backtest_config(), original)
        self.assertEqual(bt.cash, 25000)
        self.assertEqual(bt.get_indicator_cache_stats()["entries"], 1)

    def test_reset_and_isolation(self):
        bt = BacktestEngine(15000, brokerage=10)
        other = BacktestEngine(5000)
        bt.register_indicator("double", lambda bars: 2 * bars.close)
        bt.configure_indicator_cache(max_entries=4)
        data = pd.DataFrame({"close": [100, 102]})
        bt.ema(data, 2)
        settings = bt.configure_backtest(initial_capital=22000, mode="positional")
        settings["brokerage"] = 99
        self.assertEqual(bt.cash, 22000)
        self.assertEqual(bt.get_backtest_config()["brokerage"], 10)
        self.assertEqual(bt.get_indicator_cache_stats()["entries"], 0)
        bt.ema(data, 2)
        bt.reset_backtest()
        self.assertEqual(bt.cash, 22000)
        self.assertEqual(bt.get_indicator_cache_stats()["entries"], 0)
        bt.reset_backtest(restore_initial=True)
        self.assertEqual(bt.cash, 15000)
        self.assertEqual(bt.get_backtest_config()["mode"], "INTRADAY")
        self.assertEqual(bt.get_indicator_cache_stats()["max_entries"], 4)
        self.assertEqual(bt.calculate_indicator(data, "double").iloc[-1], 204)
        self.assertEqual(other.cash, 5000)
        self.assertNotIn("DOUBLE", other.get_supported_indicators())
