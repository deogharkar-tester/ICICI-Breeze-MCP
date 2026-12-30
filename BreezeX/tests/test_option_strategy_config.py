from dataclasses import FrozenInstanceError
from datetime import date, datetime
import json
from unittest import TestCase
from unittest.mock import patch

from breezex import (InvalidExpiryError, OptionStrategy, OptionStrategyConfig,
                     OptionStrategyEngine, ValidationError)


class OptionStrategyConfigTests(TestCase):
    def test_offline_defaults(self):
        with (patch("socket.socket.connect", side_effect=AssertionError),
              patch("breezex.config.resolve", side_effect=AssertionError),
              patch("breezex.api.call", side_effect=AssertionError)):
            draft = OptionStrategyEngine().build_strategy(" Example ", " nifty ")
        self.assertEqual(draft, OptionStrategy("Example", "NIFTY"))
        self.assertEqual(draft.to_dict()["config"], dict(
            mode="PAPER", exchange="INDEX", expiry=0, lots=1, max_age_seconds=5,
            risk_free_rate=None, dividend_yield=0.0))

    def test_independent_drafts_and_reset(self):
        engine = OptionStrategyEngine(lots=2, expiry=1)
        original = engine.get_strategy_config()
        engine.configure_strategy(lots=3, risk_free_rate=0.06)
        draft = engine.build_strategy("Stock", "reliance", exchange=" nse ", expiry=0)
        self.assertEqual(engine.get_strategy_config()["exchange"], "INDEX")
        self.assertEqual(engine.reset_strategy_config(), original)
        self.assertEqual(draft.config, OptionStrategyConfig(exchange="NSE", lots=3, risk_free_rate=0.06))
        self.assertEqual(OptionStrategyEngine().get_strategy_config()["lots"], 1)

    def test_immutable_and_detached(self):
        engine = OptionStrategyEngine()
        engine.get_strategy_config()["lots"] = 5
        draft = engine.build_strategy("A", "NIFTY")
        draft.to_dict()["config"]["lots"] = 9
        self.assertEqual(draft.config.lots, 1)
        with self.assertRaises(FrozenInstanceError):
            draft.config.lots = 7
        with self.assertRaises(FrozenInstanceError):
            draft.symbol = "OTHER"

    def test_expiry_round_trip(self):
        for value in ("2028-02-29", date(2028, 2, 29)):
            draft = OptionStrategyEngine(expiry=value).build_strategy("A", "NIFTY")
            data = json.loads(json.dumps(draft.to_dict()))
            self.assertEqual(data["config"]["expiry"], "2028-02-29")
            self.assertEqual(OptionStrategyConfig(**data["config"]), draft.config)

    def test_expiry_validation(self):
        for value in (-1, True, 1.5, "0", "20270228", "2027-02-29", datetime.now(), None):
            with self.subTest(value=value), self.assertRaises(InvalidExpiryError):
                OptionStrategyConfig(expiry=value)

    def test_atomic_invalid_changes(self):
        engine = OptionStrategyEngine(lots=2)
        before = engine.get_strategy_config()
        for settings in (dict(mode="LIVE"), dict(exchange="NFO"), dict(confirm_live=True),
                         dict(max_age_seconds=-1), dict(max_age_seconds=float("inf")),
                         dict(risk_free_rate=float("nan")), dict(dividend_yield=True)):
            with self.subTest(settings=settings), self.assertRaises(ValidationError):
                engine.configure_strategy(lots=4, **settings)
            self.assertEqual(engine.get_strategy_config(), before)

    def test_invalid_draft(self):
        engine = OptionStrategyEngine()
        for value in (0, -1, False, 2.5, "2"):
            with self.assertRaises(ValidationError):
                engine.build_strategy("test", "NIFTY", lots=value)
        for name, symbol in (("", "NIFTY"), ("test", "  ")):
            with self.assertRaises(ValidationError):
                engine.build_strategy(name, symbol)
        with self.assertRaises(ValidationError):
            OptionStrategy("test", "NIFTY", {})

    def test_no_live_override(self):
        with self.assertRaises(ValidationError):
            OptionStrategyEngine(mode="LIVE")
        with self.assertRaises(ValidationError):
            OptionStrategyEngine(mode="paper").build_strategy("a", "NIFTY", mode="live")
