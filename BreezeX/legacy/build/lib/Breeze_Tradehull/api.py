"""Local read-only ICICI Direct Breeze MCP server."""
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
routes = {"quotes", "historicalcharts", "optionchain", "dematholdings",
          "portfolioholdings", "portfoliopositions", "order", "funds", "margin"}
lock = Lock()
session = None


def fetch(path, data, headers):
    host = "api.icicidirect.com"
    body = json.dumps(data, separators=(",", ":"))
    url = "/breezeapi/api/v1/" + path
    if path == "historicalcharts":
        host = "breezeapi.icicidirect.com"
        url = "/api/v2/historicalcharts?" + urlencode(data)
        body = None
    conn = HTTPSConnection(host, timeout=15)
    try:
        conn.request("GET", url, body, {"Content-Type": "application/json", **headers})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError()
        result = json.loads(response.read())
        if str(result.get("Status", 200)) != "200" or result.get("Success") is None:
            raise ValueError()
        return result["Success"]
    finally:
        conn.close()


def query(path, **params):
    global session
    if path not in routes:
        raise ValueError("Unsupported endpoint")
    key, secret, token = [os.getenv("BREEZE_" + n) for n in
                          ("API_KEY", "API_SECRET", "SESSION_TOKEN")]
    if not all((key, secret, token)):
        raise ValueError("Set Breeze credentials locally and restart the server.")
    with lock:
        try:
            if not session:
                session = fetch("customerdetails", dict(SessionToken=token, AppKey=key), {})["session_token"]
            if path == "historicalcharts":
                params["exch_code"] = params.pop("exchange_code")
                headers = {"apikey": key, "X-SessionToken": session}
            else:
                stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")
                body = json.dumps(params, separators=(",", ":"))
                digest = hashlib.sha256((stamp + body + secret).encode()).hexdigest()
                headers = {"X-AppKey": key, "X-SessionToken": session,
                           "X-Timestamp": stamp, "X-Checksum": "token " + digest}
            return {"data": fetch(path, params, headers)}
        except Exception:
            session = None
            raise RuntimeError("Breeze request failed. Check session, inputs, connectivity and API limits.") from None


def contract(symbol, product, expiry, side, strike, chain=False):
    symbol = symbol.strip().upper()
    if not symbol:
        raise ValueError("Use a Breeze stock code")
    args = dict(stock_code=symbol, exchange_code="NSE" if product == "cash" else "NFO",
                product_type=product)
    if (product == "cash") != (expiry is None):
        raise ValueError("Supply expiry only for derivatives, where it is required.")
    if expiry:
        args["expiry_date"] = expiry.isoformat() + "T06:00:00.000Z"
    if product == "options":
        if not side or (strike is None and not chain) or (strike is not None and not 0 < strike < float("inf")):
            raise ValueError("Options require a side and positive strike. Chain strike is optional.")
        args["right"] = side
        if strike is not None:
            args["strike_price"] = str(strike).removesuffix(".0")
    elif side or strike is not None:
        raise ValueError("Side and strike apply only to options.")
    return args


def window(start, end, zone=UTC):
    if start.utcoffset() is None or end.utcoffset() is None or start > end:
        raise ValueError("Use ordered timestamps with explicit UTC offsets.")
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


