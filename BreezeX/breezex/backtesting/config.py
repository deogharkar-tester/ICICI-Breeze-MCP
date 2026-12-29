"""Validated simulation settings. All amounts are INR and slippage is a percentage."""
from dataclasses import dataclass
from decimal import Decimal

from ..charges import _amount
from ..exceptions import ValidationError


@dataclass(frozen=True, slots=True)
class BacktestConfig:
    """Immutable settings for a single backtest, independent of broker credentials."""

    initial_capital: Decimal = Decimal("100000")
    mode: str = "INTRADAY"
    brokerage: Decimal = Decimal("0")
    slippage: Decimal = Decimal("0")

    def __post_init__(self):
        mode = self.mode.strip().upper() if isinstance(self.mode, str) else ""
        if mode not in ("INTRADAY", "POSITIONAL", "SWING"):
            raise ValidationError("Use INTRADAY, POSITIONAL or SWING for a backtest.")
        capital = _amount(self.initial_capital, "initial_capital", positive=True)
        brokerage = _amount(self.brokerage, "brokerage")
        slippage = _amount(self.slippage, "slippage", percent=True)
        if slippage >= 100:
            raise ValidationError("Slippage must be below 100 percent.")
        object.__setattr__(self, "initial_capital", capital)
        object.__setattr__(self, "mode", mode)
        object.__setattr__(self, "brokerage", brokerage)
        object.__setattr__(self, "slippage", slippage)
