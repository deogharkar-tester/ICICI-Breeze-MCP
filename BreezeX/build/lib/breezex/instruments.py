"""Symbol aliases and derivative contract selection."""
from datetime import date
from . import contracts
from .expiry import _option, resolve_index
from .symbol_mapper import resolve, reverse_code
from .exceptions import InstrumentMasterError, InvalidExpiryError, InvalidContractError


class InstrumentsMixin:
    def download_instrument_master(self, directory=None):
        """Download validated NSE and NFO files using this client's request settings."""
        from .instrument_master import download_instrument_master
        policy = self._session.policy
        target = self._instrument_dir if directory is None else directory
        result = download_instrument_master(target, timeout=policy.timeout, max_retries=policy.max_retries)
        if directory is None:
            self._instrument_error = None
        return result

    def refresh_instruments(self, force=True):
        """Force a download or check the current daily cycle with force=False."""
        from .instrument_cache import refresh
        try:
            result = refresh(self._instrument_dir, self._session.policy, force)
        except InstrumentMasterError as error:
            self._failed_snapshot = None
            self._instrument_error = error.status
            raise
        self._failed_snapshot = result.get("downloaded_utc")
        self._instrument_error = result["error"]
        return result

    def get_instrument_status(self):
        """Inspect the shared cache, including changes made by other strategies."""
        from .instrument_cache import status
        result = status(self._instrument_dir)
        if self._instrument_error and self._failed_snapshot == result.get("downloaded_utc"):
            result["error"] = self._instrument_error
            if result["available"]:
                result["status"] = "fallback"
        return result

    def get_stock_code(self, trading_symbol, series=None):
        """Resolve an NSE symbol to the ICICI short name. Prefer EQ by default."""
        return resolve(self._instrument_dir, self.symbols, trading_symbol, series=series)

    def get_trading_symbol(self, stock_code):
        """Return the canonical NSE ExchangeCode for a Breeze ShortName."""
        return reverse_code(self._instrument_dir, stock_code)

    def get_lot_size(self, tradingsymbol, expiry=None, opt_fut=None):
        """Return units per listed NFO lot. A bare underlying defaults to nearest options."""
        option = None if opt_fut is None else _option(opt_fut)
        return contracts.lot_size(self, tradingsymbol, expiry, option)

    def get_future_script(self, underlying, expiry=0):
        """Build a dated symbol for a listed NFO future."""
        return contracts.generate(self, underlying, expiry)

    def get_option_symbol(self, underlying, expiry=0, strike=None, option_type=None):
        """Build a dated symbol for a listed NFO call or put."""
        if option_type is None:
            raise InvalidContractError("Supply an option type.")
        return contracts.generate(self, underlying, expiry, strike, option_type)

    def _code(self, name):
        # Existing strategies may pass broker codes missing from the cash master.
        return resolve(self._instrument_dir, self.symbols, name, strict=False)

    def _contract(self, name, expiry=None, side=None, strike=None):
        parsed = contracts.parse(self, name)
        if parsed:
            if any(x is not None for x in (expiry, side, strike)):
                raise InvalidContractError("Do not combine a derivative symbol with contract arguments.")
            return parsed
        symbol = self._code(name)
        if isinstance(expiry, bool):
            raise InvalidExpiryError("Use a date or expiry index.")
        if isinstance(expiry, int):
            expiry = resolve_index(self, name, expiry, option=side is not None)
        if isinstance(expiry, str):
            try:
                expiry = date.fromisoformat(expiry)
            except ValueError:
                raise InvalidExpiryError("Use a valid YYYY-MM-DD expiry.") from None
        if expiry is not None and type(expiry) is not date:
            raise InvalidExpiryError("Use a date or configured expiry index.")
        if side is not None:
            if not isinstance(side, str):
                raise InvalidContractError("Use CE or PE.")
            side = {"ce": "call", "pe": "put"}.get(side.lower(), side.lower())
            if side not in ("call", "put"):
                raise InvalidContractError("Use CE or PE")
        product = "options" if side else ("futures" if expiry else "cash")
        return dict(symbol=symbol, product=product, expiry=expiry, side=side, strike=strike)
