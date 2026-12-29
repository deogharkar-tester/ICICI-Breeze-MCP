"""Read-only ICICI Direct Breeze transport."""
from contextvars import ContextVar
from .authentication import Session
from .exceptions import (BrokerError, InvalidContractError, InvalidDateRangeError,
                         InvalidExpiryError, InvalidResponseError, InvalidSymbolError,
                         InvalidTimeframeError, ValidationError)
from numbers import Real
from .requests import run_read, respect_retry_after
from .exceptions import AuthenticationError, BreezeXError, NetworkError, rejection
import hashlib
import json
import os
from datetime import UTC, date, datetime
from http.client import HTTPSConnection
from threading import Lock
from zoneinfo import ZoneInfo
from typing import Literal
from urllib.parse import urlencode

Exchange = Literal["NSE", "NFO"]
Product = Literal["cash", "futures", "options"]
Side = Literal["call", "put"]
Interval = Literal["1second", "1minute", "5minute", "30minute", "1day"]
# Standalone read endpoints used by the MCP adapter.
routes = {"quotes", "historicalcharts", "optionchain", "dematholdings",
          "portfolioholdings", "portfoliopositions", "order", "funds", "margin"}
_client_routes = routes | {"trades", "margincalculator"}
lock = Lock()
session = None
_active = ContextVar("breezex_session", default=None)


def fetch(path, data, headers, *, timeout=15):
    host = "api.icicidirect.com"
    body = json.dumps(data, separators=(",", ":"))
    url = "/breezeapi/api/v1/" + path
    if path == "historicalcharts":
        host = "breezeapi.icicidirect.com"
        url = "/api/v2/historicalcharts?" + urlencode(data)
        body = None
    conn = HTTPSConnection(host, timeout=timeout)
    try:
        method = "POST" if path == "margincalculator" else "GET"
        conn.request(method, url, body, {"Content-Type": "application/json", **headers})
        response = conn.getresponse()
        try:
            result = json.loads(response.read())
        except (ValueError, UnicodeError):
            result = {}
        if not isinstance(result, dict):
            result = {}
        codes = {str(response.status), str(result.get("Status", 200))}
        # Breeze reports empty order windows as HTTP 200 with a null payload.
        if (path in ("order", "trades") and codes == {"200"} and result.get("Success") is None
                and str(result.get("Error", "")).strip().lower().startswith("no data ")):
            return []
        if codes != {"200"} or result.get("Success") is None:
            if codes & {"429", "503"}:
                respect_retry_after(response.getheader("Retry-After"))
            error = rejection(path, codes, result.get("Error", ""))
            if response.status in (408, 500) and type(error) is BrokerError and not result.get("Error"):
                raise NetworkError("Temporary HTTP failure.")
            if codes == {"200"} and not result.get("Error"):
                raise InvalidResponseError("Missing Breeze success payload.")
            raise error
        if not isinstance(result["Success"], (list, dict)):
            raise InvalidResponseError("Unsupported Breeze response format.")
        return result["Success"]
    finally:
        conn.close()


def call(state, method, *args, **kwargs):
    marker = _active.set(state)
    try:
        return method(*args, **kwargs)
    finally:
        _active.reset(marker)


def session_key(state):
    """Reuse the same per-client customer login for REST and market streaming."""
    key, _, token = state.values
    with state.lock:
        if not state.token:
            def authenticate():
                login = fetch("customerdetails", dict(SessionToken=token, AppKey=key), {},
                              timeout=state.policy.timeout)
                issued = login.get("session_token") if isinstance(login, dict) else None
                if not isinstance(issued, str) or not issued.strip():
                    raise AuthenticationError("Breeze did not issue a session.")
                return issued

            state.token = run_read(state.policy, authenticate, endpoint="customerdetails")
        return state.token


def query(path, **params):
    global session
    state = _active.get()
    if path not in (_client_routes if state is not None else routes):
        raise ValidationError("Unsupported endpoint")
    if state is None:
        # The standalone MCP entry points use environment credentials.
        from .config import names
        values = tuple(os.getenv(name) for name in names)
        with lock:
            if session is None or session.values != values:
                session = Session(values)
            state = session
    key, secret, _ = state.values
    with state.lock:
        try:
            session_key(state)
            if path == "historicalcharts":
                params["exch_code"] = params.pop("exchange_code")

            def attempt():
                # Sign only after waiting for capacity, including on retries.
                if path == "historicalcharts":
                    headers = {"apikey": key, "X-SessionToken": state.token}
                else:
                    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")
                    body = json.dumps(params, separators=(",", ":"))
                    digest = hashlib.sha256((stamp + body + secret).encode()).hexdigest()
                    headers = {"X-AppKey": key, "X-SessionToken": state.token,
                               "X-Timestamp": stamp, "X-Checksum": "token " + digest}
                return fetch(path, params, headers, timeout=state.policy.timeout)

            return {"data": run_read(state.policy, attempt, endpoint=path)}
        except AuthenticationError:
            state.token = None
            raise
        except BreezeXError:
            raise
        except OSError:
            raise NetworkError("Cannot reach Breeze. Check connectivity.") from None
        except Exception:
            raise InvalidResponseError("Unexpected Breeze response.") from None


def contract(symbol, product, expiry, side, strike, chain=False):
    if not isinstance(symbol, str) or not symbol.strip():
        raise InvalidSymbolError("Use a Breeze stock code.")
    symbol = symbol.strip().upper()
    if product not in ("cash", "options", "futures"):
        raise InvalidContractError("Use cash, options or futures.")
    if expiry is not None and type(expiry) is not date:
        raise InvalidExpiryError("Use a contract expiry date.")
    args = dict(stock_code=symbol, exchange_code="NSE" if product == "cash" else "NFO",
                product_type=product)
    if (product == "cash") != (expiry is None):
        raise InvalidExpiryError("Supply expiry only for derivatives, where it is required.")
    if expiry:
        args["expiry_date"] = expiry.isoformat() + "T06:00:00.000Z"
    if product == "options":
        if (side not in ("call", "put") or (strike is None and not chain)
                or (strike is not None and (not isinstance(strike, Real) or isinstance(strike, bool)
                                            or not 0 < strike < float("inf")))):
            raise InvalidContractError("Options require a side and positive strike. Chain strike is optional.")
        args["right"] = side
        if strike is not None:
            args["strike_price"] = str(strike).removesuffix(".0")
    elif side or strike is not None:
        raise InvalidContractError("Side and strike apply only to options.")
    if product == "futures":
        args.update(right="others", strike_price="0")
    return args


def window(start, end, zone=UTC):
    if start.utcoffset() is None or end.utcoffset() is None or start > end:
        raise InvalidDateRangeError("Use ordered timestamps with explicit UTC offsets.")
    def fmt(t):
        return t.astimezone(zone).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return dict(from_date=fmt(start), to_date=fmt(end))


def quote(symbol: str, product: Product = "cash", expiry: date | None = None,
          side: Side | None = None, strike: float | None = None) -> dict:
    """Latest quote snapshot by Breeze code. NSE cash or NFO futures/options."""
    return query("quotes", **contract(symbol, product, expiry, side, strike))


def history(symbol: str, interval: Interval, start: datetime, end: datetime,
            product: Product = "cash", expiry: date | None = None,
            side: Side | None = None, strike: float | None = None) -> dict:
    """OHLCV for one Breeze request. Use ISO timestamps with offsets, up to 1000 candles."""
    if interval not in ("1second", "1minute", "5minute", "30minute", "1day"):
        raise InvalidTimeframeError("Unsupported Breeze candle interval.")
    return query("historicalcharts", interval=interval, **window(start, end, ZoneInfo("Asia/Kolkata")),
                 **contract(symbol, product, expiry, side, strike))


def option_chain(symbol: str, expiry: date, side: Side, strike: float | None = None) -> dict:
    """NFO quotes including open interest for one expiry and one side."""
    return query("optionchain", **contract(symbol, "options", expiry, side, strike, True))


def holdings() -> dict:
    """Demat holdings."""
    return query("dematholdings")


def portfolio(exchange: Exchange = "NSE") -> dict:
    """Portfolio holdings by exchange."""
    return query("portfolioholdings", exchange_code=exchange)


def positions() -> dict:
    """Current portfolio positions."""
    return query("portfoliopositions")


def orders(exchange: Exchange, start: datetime, end: datetime) -> dict:
    """Read order book for an exchange and ISO timestamps with offsets."""
    return query("order", exchange_code=exchange, **window(start, end))


def funds() -> dict:
    """Available funds and allocations."""
    return query("funds")


def margins(exchange: Exchange = "NFO") -> dict:
    """Account margin details by exchange."""
    return query("margin", exchange_code=exchange)


