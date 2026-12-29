"""Signal-only backtest strategies evaluated at completed candle ends."""
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, replace
from inspect import signature

from ..exceptions import ValidationError
from ..indicators import _BUILTINS, _name, _period


@dataclass(frozen=True)
class _Strategy:
    name: str
    indicators: dict | None = None
    callback: object = None
    parameters: dict | None = None
    entry: object = None
    exit: object = None


def _definition(name, strategy, indicators, parameters):
    if not isinstance(name, str) or not name.strip():
        raise ValidationError("Supply a strategy name.")
    name = name.strip()
    if indicators is not None:
        if not isinstance(indicators, Mapping) or not indicators:
            raise ValidationError("Supply a nonempty indicator mapping.")
        # Only audited built-ins can be evaluated on the full history.
        for key in indicators:
            if _name(key) not in _BUILTINS:
                raise ValidationError("Use custom indicators inside a per-candle strategy callback.")
        indicators = deepcopy(dict(indicators))
    if strategy is not None:
        if not callable(strategy):
            raise ValidationError("Supply a callable strategy.")
        try:
            signature(strategy).bind(None, **parameters)
        except (TypeError, ValueError):
            raise ValidationError("Strategy must accept history and the supplied parameters.") from None
        return _Strategy(name, indicators, strategy, deepcopy(parameters))
    if name.upper() == "EMA_CROSSOVER":
        if indicators is not None or parameters.keys() - {"fast_ema", "slow_ema"}:
            raise ValidationError("EMA_CROSSOVER accepts fast_ema and slow_ema only.")
        fast = _period(parameters.get("fast_ema", 9))
        slow = _period(parameters.get("slow_ema", 21))
        if fast >= slow:
            raise ValidationError("fast_ema must be smaller than slow_ema.")
        return _Strategy(name, {"ema": [fast, slow]},
                         entry=(f"EMA_{fast}", "crossover", f"EMA_{slow}"),
                         exit=(f"EMA_{fast}", "crossunder", f"EMA_{slow}"))
    if parameters:
        raise ValidationError("Custom parameters require a strategy callback.")
    return _Strategy(name, indicators)


def _callback_signal(source, definition, i):
    import pandas as pd
    history = source.iloc[:i+1].copy()
    value = definition.callback(history, **deepcopy(definition.parameters))
    if value is None or value is pd.NA:
        return pd.NA
    if not isinstance(value, str) or value.strip().upper() not in ("BUY", "SELL", "HOLD", "CONFLICT"):
        raise ValidationError(f"Invalid strategy signal at candle {i}.")
    return value.strip().upper()


def _callback_signals(frame, definition):
    import pandas as pd
    signals = pd.Series(pd.NA, index=frame.index, dtype="string")
    source = frame.copy()
    source.attrs.clear()
    for i, warmup in enumerate(source.is_warmup):
        if not warmup:
            signals.iloc[i] = _callback_signal(source, definition, i)
    return signals


class BacktestStrategyMixin:
    def register_strategy(self, name, strategy=None, *, indicators=None, **parameters):
        """Replace the active strategy with a named preset, ruleset or trusted callback."""
        definition = _definition(name, strategy, indicators, parameters)
        with self._lock:
            self._strategy = definition

    def _set_rules(self, side, conditions, logic):
        if not isinstance(logic, str) or logic.strip().upper() not in ("AND", "OR"):
            raise ValidationError("Use AND or OR logic.")
        if conditions is not None:
            if not isinstance(conditions, (list, tuple, Mapping, str)) or not conditions:
                raise ValidationError("Supply nonempty conditions or None to clear the side.")
            rules = conditions if isinstance(conditions, list) else [conditions]
            conditions = {logic.strip().upper(): deepcopy(rules)}
        with self._lock:
            active = self._strategy or _Strategy("RULES")
            if active.callback is not None:
                raise ValidationError("Register a rule strategy before setting conditions.")
            self._strategy = replace(active, **{side: conditions})

    def set_entry_conditions(self, conditions, *, logic="AND"):
        """Set BUY conditions using Phase 8 condition syntax."""
        self._set_rules("entry", conditions, logic)

    def set_exit_conditions(self, conditions, *, logic="AND"):
        """Set SELL conditions using Phase 8 condition syntax."""
        self._set_rules("exit", conditions, logic)

    def _strategy_frame(self, *, replay=False):
        with self._lock:
            strategy = self._strategy
            if self._data is None:
                raise ValidationError("Prepare or load backtest candles first.")
            if strategy is None and replay:
                return self._data.copy(), None
            if strategy is None or (strategy.callback is None and
                                    strategy.entry is None and strategy.exit is None):
                raise ValidationError("Register a strategy or supply entry or exit conditions.")
            frame = self._data.copy()
        if "signal" in frame:
            raise ValidationError("Remove the reserved SIGNAL column before running a strategy.")
        if strategy.indicators:
            frame = self.calculate_indicators(frame, strategy.indicators, completed_only=True)
        if strategy.callback is not None:
            if replay:
                return frame, strategy
            signals = _callback_signals(frame, strategy)
        else:
            signals = self.generate_signal(frame, strategy.entry, strategy.exit, completed_only=True)
        frame["SIGNAL"] = signals.mask(frame.is_warmup)
        frame.attrs["strategy"] = strategy.name
        return frame, strategy

    def run_backtest(self, *, execute_orders=False, quantity=None, limit_fill="TOUCH"):
        """Return signals, optionally simulating next-open market fills."""
        if type(execute_orders) is not bool:
            raise ValidationError("execute_orders must be boolean.")
        if not execute_orders:
            return self._strategy_frame()[0]
        replay = self.replay_candles(execute_orders=True, quantity=quantity, limit_fill=limit_fill)
        replay._finish()
        result = replay.history()
        result.attrs.update(mode=replay._config.mode, bars=len(result), strategy=replay.strategy_name,
                            orders=replay.get_orderbook(),
                            trades=replay.get_tradebook(), capital=replay.get_capital_status(),
                            costs=replay.get_cost_summary())
        return result

    def replay_candles(self, *, speed=0, execute_orders=False, quantity=None, limit_fill="TOUCH"):
        """Replay candles with manual orders or opt-in automatic strategy execution."""
        from .replay import CandleReplay
        with self._lock:
            frame, strategy = self._strategy_frame(replay=True)
            config, sizing = self._config, self._effective_sizing()
            contract = self._contract
            rules = self._exits
            session_rules = self._session_rules
            schedules = tuple(sorted(self._schedules.items(), reverse=True))
        atr = None
        if rules.stop and rules.stop[0] == "atr_multiplier":
            atr = self.atr(frame, rules.stop[2]).shift(1)
        return CandleReplay(frame, strategy, speed, contract=contract, execute_orders=execute_orders,
                            quantity=quantity, limit_fill=limit_fill, config=config, sizing=sizing,
                            rules=rules, atr=atr, schedules=schedules, session_rules=session_rules)
