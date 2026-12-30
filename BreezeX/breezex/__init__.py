"""Public BreezeX API. Importing the package performs no network requests."""
from . import api, config
from .authentication import Session
from .client import BreezeX
from .automation import StrategyConfig, StrategyDefinition, StrategyEngine
from .backtesting import BacktestConfig, BacktestEngine
from .indicators import IndicatorEngine
from .option_strategy import OptionLeg, OptionStrategy, OptionStrategyConfig, OptionStrategyEngine
from .orders import OrderPreview
from .instrument_master import download_instrument_master
from .logger import configure_logging, disable_logging
from .exceptions import (AuthenticationError, BreezeXError, ConfigurationError,
                         NetworkError, RateLimitError, SessionExpiredError)

from .exceptions import (
    InstrumentMasterError, InstrumentDownloadError, InvalidInstrumentMasterError,
    CalendarUnavailableError, ValidationError,
    InvalidSymbolError,
    InvalidExpiryError,
    InvalidTimeframeError,
    InvalidDateRangeError,
    InvalidContractError,
    MarketDataUnavailableError, StaleQuoteError,
    DuplicateOrderError, BatchCancellationError, BatchExitError, BrokerError, OrderOutcomeUnknown,
    InvalidResponseError,
    IncompleteHistoryError,
)

__all__ = [
    "OptionLeg", "OptionStrategy", "OptionStrategyConfig", "OptionStrategyEngine",
    "StrategyConfig", "StrategyDefinition", "StrategyEngine",
    "BacktestConfig", "BacktestEngine", "IndicatorEngine", "OrderPreview",
    "download_instrument_master", "InstrumentMasterError", "InstrumentDownloadError", "InvalidInstrumentMasterError",
    "CalendarUnavailableError", "ValidationError",
    "InvalidSymbolError",
    "InvalidExpiryError",
    "InvalidTimeframeError",
    "InvalidDateRangeError",
    "InvalidContractError",
    "MarketDataUnavailableError", "StaleQuoteError",
    "DuplicateOrderError", "BatchCancellationError", "BatchExitError", "BrokerError", "OrderOutcomeUnknown",
    "InvalidResponseError",
    "IncompleteHistoryError",
    "configure_logging", "disable_logging", "BreezeX", "AuthenticationError", "BreezeXError", "ConfigurationError",
    "NetworkError", "RateLimitError", "SessionExpiredError", "Session", "api", "config",
]
