from dataclasses import FrozenInstanceError
from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from breezex import (InvalidSymbolError, InvalidTimeframeError, StrategyConfig,
                     StrategyDefinition, StrategyEngine, ValidationError)


class StrategyConfigTests(TestCase):
    def test_offline_defaults(self):
        with (patch("breezex.config.resolve", side_effect=AssertionError("credentials")),
              patch("socket.socket.connect", side_effect=AssertionError("network")),
              patch("breezex.BreezeX.__init__", side_effect=AssertionError("broker"))):
            engine = StrategyEngine()
            self.assertEqual(engine.get_strategy_config(), dict(mode="PAPER", timeframe=5,
                             trigger="CANDLE_CLOSE", warmup_bars=0, max_age_seconds=60))
            self.assertEqual(engine.build_strategy("Demo", "nifty").config, StrategyConfig())

    def test_normalization_and_round_trip(self):
        engine = StrategyEngine(mode=" paper ", timeframe=" 1day ", trigger="tick")
        settings = engine.get_strategy_config()
        self.assertEqual(settings["timeframe"], "DAY")
        self.assertEqual(settings["trigger"], "TICK")
        self.assertEqual(StrategyEngine(**settings).get_strategy_config(), settings)
        self.assertEqual(engine.configure_strategy(timeframe="375minute")["timeframe"], 375)

    def test_paper_only(self):
        for mode in ("LIVE", "simulation", None, True):
            with self.subTest(mode=mode), self.assertRaises(ValidationError):
                StrategyEngine(mode=mode)
        with self.assertRaises(ValidationError):
            StrategyEngine().build_strategy("Demo", "NIFTY", mode="LIVE")

    def test_invalid_timeframes(self):
        for value in (False, 0, 376, 5.0, "5min", None):
            with self.subTest(value=value), self.assertRaises(InvalidTimeframeError):
                StrategyConfig(timeframe=value)

    def test_invalid_limits(self):
        for value in (-1, float("nan"), float("inf"), True, None, "15"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                StrategyConfig(max_age_seconds=value)
        for value in (-1, 1.5, False, "20"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                StrategyConfig(warmup_bars=value)
        self.assertEqual(StrategyConfig(max_age_seconds=0).max_age_seconds, 0)

    def test_updates_atomic(self):
        engine = StrategyEngine(timeframe=10)
        original = engine.get_strategy_config()
        for invalid in (dict(mode="LIVE"), dict(trigger="instant"), dict(unknown=1)):
            with self.assertRaises(ValidationError):
                engine.configure_strategy(timeframe=1, **invalid)
            self.assertEqual(engine.get_strategy_config(), original)

    def test_independent_defaults(self):
        a, b = StrategyEngine(timeframe=10), StrategyEngine()
        changed = a.configure_strategy(timeframe=2)
        changed["timeframe"] = 3
        self.assertEqual(a.get_strategy_config()["timeframe"], 2)
        self.assertEqual(b.get_strategy_config()["timeframe"], 5)
        self.assertEqual(a.reset_strategy_config()["timeframe"], 10)

    def test_draft_snapshot(self):
        engine = StrategyEngine(warmup_bars=25)
        draft = engine.build_strategy(" Test ", " nifty 50 ", exchange=" index ", timeframe=15)
        engine.configure_strategy(warmup_bars=1)
        self.assertEqual((draft.name, draft.symbol, draft.exchange), ("Test", "NIFTY 50", "INDEX"))
        self.assertEqual(draft.config, StrategyConfig(timeframe=15, warmup_bars=25))
        self.assertEqual(engine.get_strategy_config()["timeframe"], 5)
        with self.assertRaises(FrozenInstanceError):
            draft.config.mode = "LIVE"
        with self.assertRaises(FrozenInstanceError):
            draft.name = "Other"

    def test_definition_validation(self):
        bot = StrategyEngine()
        with self.assertRaises(InvalidSymbolError):
            bot.build_strategy("Demo", " ")
        with self.assertRaises(ValidationError):
            bot.build_strategy("", "NIFTY")
        with self.assertRaises(ValidationError):
            bot.build_strategy("Demo", "NIFTY", exchange="OTHER")
        with self.assertRaises(ValidationError):
            StrategyDefinition("Demo", "NIFTY", {})

    def test_indicators(self):
        bars = pd.DataFrame({"close": [10, 15, 20]})
        self.assertEqual(StrategyEngine().sma(bars, 3).iloc[-1], 15)
