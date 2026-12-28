"""Public strategy client and session lifecycle."""
from threading import RLock

from . import api, config
from .stream import StreamMixin, MarketStream
from .authentication import Session
from .requests import RequestPolicy
from .exceptions import BreezeXError, InstrumentMasterError
from .instrument_cache import cache_root
from .instruments import InstrumentsMixin
from .instrument_frame import InstrumentFrameMixin
from .expiry import ExpiryMixin
from .pricing import PricingMixin
from .symbol_mapper import normalize
from .market_data import MarketDataMixin
from .historical import HistoricalDataMixin
from .options import OptionsMixin
from .portfolio import PortfolioMixin
from .trading_calendar import TradingCalendarMixin
from .orders import OrderMixin
from .order_updates import OrderUpdates, OrderUpdatesMixin
from .order_safety import OrderSafety
from .order_tracking import OrderTrackingMixin
from .trades import TradeMixin
from .exits import ExitMixin


class BreezeX(OrderUpdatesMixin, ExitMixin, TradeMixin, OrderTrackingMixin, OrderMixin, StreamMixin, InstrumentsMixin, InstrumentFrameMixin, ExpiryMixin, PricingMixin, MarketDataMixin, HistoricalDataMixin, OptionsMixin, PortfolioMixin, TradingCalendarMixin):
    """Personal trading client with an isolated login session."""

    def __init__(self, symbols=None, expiries=None, *, api_key=None, api_secret=None, session_token=None,
                 timeout=15, max_retries=2, auto_refresh=True, instrument_dir=None):
        values = (api_key, api_secret, session_token)
        self._session = Session(config.resolve() if all(v is None for v in values) else values,
                                RequestPolicy(timeout, max_retries))
        self._stream = MarketStream()
        self._order_updates = OrderUpdates()
        self._stream.ticks.paper.notify = self._order_updates.paper
        self._mode_lock = RLock()
        self._order_safety = OrderSafety()
        self._mode_generation = 0
        self._trading_mode = "PAPER"
        self.symbols = {"ICICIBANK": "ICIBAN", "ICIBANK": "ICIBAN"}
        self.symbols.update({normalize(k): normalize(v) for k, v in (symbols or {}).items()})
        self.expiries = expiries or {}
        self._instrument_dir = cache_root(instrument_dir)
        self._instrument_error = None
        self._failed_snapshot = None
        if auto_refresh:
            try:
                self.refresh_instruments(force=False)
            except InstrumentMasterError as error:
                # Keep unrelated account and quote methods usable during an outage.
                self._instrument_error = error.status

    def _call(self, method, *args, **kwargs):
        return api.call(self._session, method, *args, **kwargs)

    def _probe(self):
        # A signed request also verifies the secret, unlike login alone.
        self._call(api.quote, "NIFTY")

    def get_session_status(self):
        """Perform a live signed check without returning broker or account data."""
        try:
            self._probe()
        except BreezeXError as exc:
            return {"connected": False, "status": exc.status}
        return {"connected": True, "status": "active"}

    def is_connected(self):
        return self.get_session_status()["connected"]

    def renew_session(self, session_token):
        """Validate a new login token before replacing this client's session in memory."""
        key, secret, _ = self._session.values
        candidate = Session((key, secret, session_token), self._session.policy)
        api.call(candidate, api.quote, "NIFTY")
        with self._order_updates.lifecycle, self._stream.lock:
            self._order_updates.stop()
            self._stream.close()
            with self._mode_lock:
                self._session = candidate
                self._trading_mode = "PAPER"
