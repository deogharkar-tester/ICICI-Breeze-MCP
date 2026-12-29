"""Offline backtesting context with the standard BreezeX indicator engine."""
from dataclasses import asdict, fields, replace

from ..exceptions import ValidationError
from ..indicators import IndicatorEngine
from .portfolio import PortfolioBacktests
from .optimization import Optimization
from .walk_forward import WalkForward
from .reports import BacktestReports
from .robustness import Robustness
from .multileg import MultiLegOptions
from .derivatives import DerivativeData
from .config import BacktestConfig
from .costs import CostSettings
from .capital import CapitalSettings
from .data import BacktestDataMixin
from .strategy import BacktestStrategyMixin
from .sessions import TradingSession, SessionSettings
from .protection import ExitRules, ExitSettings


class BacktestEngine(PortfolioBacktests, Robustness, WalkForward, Optimization, BacktestReports, MultiLegOptions, DerivativeData, SessionSettings, CostSettings, CapitalSettings, ExitSettings, BacktestStrategyMixin, BacktestDataMixin, IndicatorEngine):
    """Independent simulation settings and cash, without a broker session."""

    def __init__(self, initial_capital=100000, *, mode="INTRADAY", brokerage=0, slippage=0):
        super().__init__()
        self._data = None
        self._contract = None
        self._strategy = None
        self._exits = ExitRules()
        self._sizing = None
        self._schedules = {}
        self._session_rules = TradingSession()
        self._initial_config = BacktestConfig(initial_capital, mode, brokerage, slippage)
        self._config = self._initial_config
        self._cash = self._config.initial_capital

    @property
    def cash(self):
        """Current simulated cash in INR as a Decimal."""
        with self._lock:
            return self._cash

    def get_backtest_config(self):
        """Return an independent dictionary of the current settings."""
        with self._lock:
            return asdict(self._config)

    def configure_backtest(self, **changes):
        """Validate all changes together and start fresh with the resulting settings."""
        unknown = changes.keys() - {field.name for field in fields(BacktestConfig)}
        if unknown:
            raise ValidationError(f"Unknown backtest settings: {', '.join(sorted(unknown))}.")
        with self._lock:
            if changes:
                updated = replace(self._config, **changes)
                if updated != self._config:
                    self._reset(updated)
            return asdict(self._config)

    def reset_backtest(self, *, restore_initial=False):
        """Reset cash and cached calculations, optionally restoring constructor settings."""
        if type(restore_initial) is not bool:
            raise ValidationError("restore_initial must be boolean.")
        with self._lock:
            self._reset(self._initial_config if restore_initial else self._config)

    def _reset(self, config):
        self._config = config
        self._cash = config.initial_capital
        self.clear_indicator_cache()
