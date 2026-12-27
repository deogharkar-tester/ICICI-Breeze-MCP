"""One synchronous Socket.IO market connection per BreezeX instance."""
from base64 import b64decode
from threading import RLock

from . import api, stream_tokens
from .exceptions import (AuthenticationError, BreezeXError, ConfigurationError,
                         NetworkError, ValidationError)
from .trading_calendar import _now
from .symbol_mapper import normalize
from .ticks import TickRouter

MARKET_URL = "https://livestream.icicidirect.com"


def _new_socket(timeout):
    try:
        import socketio
    except ImportError:
        raise ConfigurationError("Install the BreezeX websocket extra with pip install 'breezex[websocket]'.") from None
    return socketio.Client(reconnection=False, handle_sigint=False, request_timeout=timeout,
                           ssl_verify=True, logger=False, engineio_logger=False)


def _auth(session):
    issued = api.session_key(session)
    try:
        user, token = b64decode(issued, validate=True).decode("ascii").split(":")
        if not all(x and x.isprintable() and not any(c.isspace() for c in x) for x in (user, token)):
            raise ValueError
    except ValueError:
        raise AuthenticationError("Invalid Breeze streaming session.") from None
    return {"user": user, "token": token}


class MarketStream:
    def __init__(self):
        self.lock = RLock()
        self.socket = None
        self.since = None
        self.state = "disconnected"
        # Token -> observed aliases. One broker room per token, including feed prefix.
        self.rooms = {}
        self.ticks = TickRouter()

    def status(self):
        with self.lock:
            if self.socket is not None and not self.socket.connected:
                self.ticks.detach(self.socket)
                self.rooms.clear()
                self.state = "dropped"
                self.since = None
            return dict(connected=self.state == "connected", status=self.state, connected_at=self.since)

    def close(self):
        with self.lock:
            if self.socket is not None:
                try:
                    self.socket.disconnect()
                except Exception:
                    raise NetworkError("Breeze WebSocket disconnect failed.") from None
            self.rooms.clear()
            self.ticks.detach(self.socket)
            self.socket = self.since = None
            self.state = "disconnected"

    def require_connection(self):
        if not self.status()["connected"]:
            raise NetworkError("Connect the market socket with ws_connect() first.")

    def emit(self, action, token):
        self.require_connection()
        try:
            self.socket.emit(action, token)
        except Exception:
            self.status()
            raise NetworkError("WebSocket subscription change failed. Check get_ws_subscriptions().") from None
        self.require_connection()

    def change(self, client, names, feed, join):
        with self.lock:
            self.require_connection()
            if feed not in ("quote", "depth"):
                raise ValidationError("Use feed='quote' or feed='depth'.")
            try:
                requested = [names] if isinstance(names, str) else list(names)
            except TypeError:
                raise ValidationError("Supply a symbol or iterable of symbols.") from None
            labels = list(dict.fromkeys(normalize(name) for name in requested))
            prefix = "4.1!" if feed == "quote" else "4.2!"
            known = {name: token for token, aliases in self.rooms.items()
                     if token.startswith(prefix) for name in aliases}
            # Preflight the whole batch. Stored aliases allow removal even after expiry.
            resolve = labels if join else [name for name in labels if name not in known]
            tokens = client.get_ws_tokens(resolve, feed=feed) if resolve else {}
            if join and any(name in known and known[name] != token for name, token in tokens.items()):
                raise ValidationError("Token changed. Unsubscribe the old symbol before subscribing again.")
            changed = {}
            for name in labels:
                token = tokens[name] if name in tokens else known[name]
                if join:
                    if token not in self.rooms:
                        if feed == "quote":
                            self.ticks.add(token, name)
                        try:
                            self.emit("join", token)
                        except BaseException:
                            self.ticks.remove(token)
                            raise
                        self.rooms[token] = {}
                        changed[name] = token
                    elif feed == "quote":
                        self.ticks.add(token, name)
                    self.rooms[token][name] = None
                elif token in self.rooms:
                    self.emit("leave", token)
                    self.ticks.remove(token)
                    del self.rooms[token]
                    changed[name] = token
            return changed

    def connect(self, client, timeout):
        with self.lock:
            if self.status()["connected"]:
                return self.status()
            self.close()
            try:
                self.socket = _new_socket(timeout)
                self.ticks.attach(self.socket)
                self.socket.connect(MARKET_URL, auth=_auth(client._session),
                                    headers={"User-Agent": "python-socketio[client]/socket"},
                                    transports=["websocket"], wait_timeout=timeout)
                if not self.socket.connected:
                    raise NetworkError("Breeze WebSocket connection was not established.")
                self.since = _now()
                self.state = "connected"
                return self.status()
            except BaseException as error:
                # Keyboard interrupts during handshake also need socket cleanup.
                try:
                    self.close()
                except NetworkError:
                    pass
                self.state = "failed"
                if isinstance(error, BreezeXError) or not isinstance(error, Exception):
                    raise
                raise NetworkError("Breeze market WebSocket handshake failed.") from None


class StreamMixin:
    def set_tick_callback(self, callback):
        """Set one background quote callback, or pass None to stop delivery."""
        self._stream.ticks.set_callback(callback)

    def wait_for_tick(self, tradingsymbol=None, *, timeout=10):
        """Wait for the next quote from current subscriptions. Return None on timeout."""
        self._stream.require_connection()
        return self._stream.ticks.wait(tradingsymbol, timeout)

    def get_live_ltp(self, tradingsymbol, *, timeout=10):
        """Return the next streamed price for a subscribed name, or None on timeout."""
        tick = self.wait_for_tick(tradingsymbol, timeout=timeout)
        return tick["ltp"] if tick else None

    def get_tick_stats(self):
        """Cumulative delivery counters for this client."""
        with self._stream.ticks.condition:
            return self._stream.ticks.stats.copy()


    def ws_subscribe(self, names, *, feed="quote"):
        """Return only newly emitted joins, keyed by normalized symbol."""
        return self._stream.change(self, names, feed, True)

    def ws_unsubscribe(self, names, *, feed="quote"):
        """Leave matching rooms. Any alias removes the entire token."""
        return self._stream.change(self, names, feed, False)

    def get_ws_subscriptions(self):
        """Snapshot of locally requested feeds, without broker acknowledgement."""
        with self._stream.lock:
            self._stream.status()
            result = {"quote": {}, "depth": {}}
            for token, aliases in self._stream.rooms.items():
                feed = "quote" if token.startswith("4.1!") else "depth"
                result[feed][next(iter(aliases))] = token
            return result

    def ws_unsubscribe_all(self, *, feed=None):
        """Leave all requested rooms or one feed, returning the number removed."""
        if feed not in (None, "quote", "depth"):
            raise ValidationError("Use quote, depth or None.")
        with self._stream.lock:
            current = self.get_ws_subscriptions()
            return sum(len(self.ws_unsubscribe(names, feed=kind))
                       for kind, names in current.items() if names and feed in (None, kind))


    def get_ws_tokens(self, names, *, feed="quote", **contract):
        """Resolve a batch of subscription identifiers without connecting."""
        return stream_tokens.resolve(self, names, feed, contract)

    def get_ws_token(self, tradingsymbol, *, feed="quote", **contract):
        """Return a single quote or depth identifier from the local master."""
        return self.get_ws_tokens([tradingsymbol], feed=feed, **contract)[tradingsymbol]

    def get_instrument_token(self, tradingsymbol, **contract):
        """Return the original master token as text, preserving leading zeros."""
        return self.get_ws_token(tradingsymbol, **contract).split("!", 1)[1]


    def ws_connect(self, *, timeout=10):
        """Connect the market feed. Repeated calls reuse a healthy socket."""
        if type(timeout) not in (float, int) or not 0 < timeout <= 120:
            raise ValidationError("Use a WebSocket timeout above 0 and up to 120 seconds.")
        return self._stream.connect(self, timeout)

    def get_ws_status(self):
        """Read local transport status without a REST request."""
        return self._stream.status()

    def is_ws_connected(self):
        return self.get_ws_status()["connected"]

    def ws_disconnect(self):
        """Close this client's market feed, retaining its REST session."""
        self._stream.close()
