"""Gross realized and open P&L, in INR."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext

from .exceptions import InvalidResponseError, MarketDataUnavailableError, ValidationError
from .holdings import _prices
from .portfolio import _exchange, _live_positions
from .symbol_mapper import normalize
from .realized import live_realized


def _average(value):
    try:
        amount = Decimal(str(value))
        if amount.is_finite() and 0 < amount < 10**18:
            return amount
    except InvalidOperation:
        pass
    raise InvalidResponseError("Missing or invalid average entry price.")


class PnlMixin:
    def get_realized_pnl(self, tradingsymbol=None, *, exchange=None, mode=None, opening_positions=None):
        """Gross closed INR for this paper client or today's reconciled LIVE fills."""
        name = normalize(tradingsymbol) if tradingsymbol is not None else None
        segment = _exchange(exchange) if exchange is not None else None
        with self._mode_lock:
            source = self._trading_mode if mode is None else mode
            if not isinstance(source, str) or source.upper() not in ("PAPER", "LIVE"):
                raise ValidationError("Use PAPER or LIVE.")
            state = self._session
            if source.upper() == "PAPER":
                if opening_positions is not None:
                    raise ValidationError("Opening positions apply only to LIVE trade reconstruction.")
                router = self._stream.ticks
                with router.condition:
                    gains = router.paper.realized.copy()
        if source.upper() == "LIVE":
            gains = live_realized(self, state, segment, name, opening_positions)
        with localcontext() as context:
            context.prec = 48
            total = sum((gain for (symbol, ex), gain in gains.items()
                         if (not name or name == symbol) and (not segment or segment == ex)), Decimal(0))
            return float(total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

    def get_unrealized_pnl(self, tradingsymbol=None, *, exchange=None, mode=None, prices=None, max_age_seconds=5):
        """Gross open INR for one symbol or all selected positions."""
        name = normalize(tradingsymbol) if tradingsymbol is not None else None
        return self._open_pnl(name, exchange, mode, prices, max_age_seconds)

    def get_live_pnl(self, *, exchange=None, mode=None, prices=None, max_age_seconds=5):
        """Gross unrealized INR across open positions. Uses cached ticks unless prices are supplied."""
        return self._open_pnl(None, exchange, mode, prices, max_age_seconds)

    def get_position_pnl(self, tradingsymbol, *, exchange=None, mode=None, prices=None, max_age_seconds=5):
        """Gross unrealized INR for one exact trading symbol, or zero if flat or absent."""
        return self._open_pnl(normalize(tradingsymbol), exchange, mode, prices, max_age_seconds)

    def _open_pnl(self, name, exchange, mode, prices, age):
        segment = _exchange(exchange) if exchange is not None else None
        if type(age) not in (int, float) or not 0 <= age < float("inf"):
            raise ValidationError("Use a finite nonnegative max_age_seconds.")
        marks = _prices(prices) if prices is not None else None
        with self._mode_lock:
            source = self._trading_mode if mode is None else mode
            if not isinstance(source, str) or source.upper() not in ("PAPER", "LIVE"):
                raise ValidationError("Use PAPER or LIVE.")
            state = self._session
            if source.upper() == "PAPER":
                router = self._stream.ticks
                with router.condition:
                    costs = router.paper.open_costs.copy()
        if source.upper() == "LIVE":
            costs = _live_positions(self, state, segment, with_cost=True)

        selected = {}
        for (symbol, ex), (units, average) in costs.items():
            if (name and name != symbol) or (segment and segment != ex):
                continue
            if symbol in selected:
                raise ValidationError("Specify an exchange for ambiguous trading symbols.")
            selected[symbol] = units, _average(average)
        if not selected:
            return 0.0
        if marks is None:
            ticks = self.get_cached_ltp_data(list(selected), max_age_seconds=age)
            for symbol in selected:
                if ticks.get(symbol) is None:
                    raise MarketDataUnavailableError(f"Missing or stale cached LTP for {symbol}.")
            marks = _prices(ticks)
        with localcontext() as context:
            context.prec = 48
            total = Decimal(0)
            for symbol, (units, average) in selected.items():
                if symbol not in marks:
                    raise ValidationError(f"Missing price for {symbol}.")
                total += (marks[symbol] - average) * units
            return float(total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
