"""One synchronous Socket.IO market connection per BreezeX instance."""
from base64 import b64decode
from threading import Event, RLock, Thread

from . import api, stream_tokens, depth, live_candles
from .exceptions import (AuthenticationError, BreezeXError, ConfigurationError,
                         NetworkError, ValidationError)
from .trading_calendar import _now
from .symbol_mapper import normalize
from .ticks import TickRouter
from .live_indicators import LiveIndicatorMixin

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
    def __init__(self, notifications=None):
        self.notifications = notifications
        self.lock = RLock()
        self.policy = None
        self.cancel = Event()
        self.lost = Event()
        self.generation = 0
        self.restoring = False
        self.socket = None
        self.since = None
        self.state = "disconnected"
        # Token -> observed aliases. One broker room per token, including feed prefix.
        self.rooms = {}
        self.ticks = TickRouter()
        self.depth = TickRouter("depth", depth.parse)

    def _detach(self, socket):
        self.ticks.detach(socket)
        self.depth.detach(socket)

    def _attach(self, socket):
        def receive(packet=None, *args):
            if isinstance(packet, (list, tuple)) and packet and isinstance(packet[0], str):
                router = self.depth if packet[0].startswith("4.2!") else self.ticks
                router.receive(socket, packet)

        lost = self.lost = Event()
        if self.notifications is None:
            self.ticks.attach(socket)
            self.depth.attach(socket)
            socket.on("stock", receive)
        else:
            socket.on("order", lambda *args: self.notifications.live(socket, *args))

        def disconnected(*args):
            lost.set()
            self._detach(socket)
            if not self.policy and self.socket is socket:
                self.ticks.clear_watches()
            # disconnect() may join this reader while holding the lifecycle lock.
            if self.policy and self.socket is socket and not self.restoring:
                Thread(target=self.status, daemon=True).start()

        socket.on("disconnect", disconnected)

    def status(self):
        with self.lock:
            if self.socket is not None and (self.lost.is_set() or not self.socket.connected):
                self._detach(self.socket)
                if not self.policy:
                    self.ticks.clear_watches()
                self.state = "dropped"
                self.since = None
                if self.policy and not self.restoring:
                    plan = {"quote": [], "depth": []}
                    for token, aliases in self.rooms.items():
                        plan["quote" if token.startswith("4.1!") else "depth"].extend(aliases)
                    self.socket = None
                    self.state = "reconnecting"
                    Thread(target=self._recover, args=(self.cancel, plan, *self.policy),
                           name="BreezeX-reconnect", daemon=True).start()
                self.rooms.clear()
            return dict(connected=self.state == "connected", status=self.state, connected_at=self.since)

    def _recover(self, cancel, plan, client, timeout, retries, delay):
        for attempt in range(retries):
            if cancel.wait(min(30, delay * 2 ** attempt)):
                return
            with self.lock:
                if cancel.is_set():
                    return
                self.restoring = True
                try:
                    self._open(client, timeout)
                    for feed, names in plan.items():
                        if names:
                            self.change(client, names, feed, True)
                    self.require_connection()
                except Exception as error:
                    self._dispose(quiet=True)
                    if not isinstance(error, NetworkError) or attempt + 1 == retries:
                        self.ticks.clear_watches()
                        self.state = "failed"
                        return
                    self.state = "reconnecting"
                else:
                    return
                finally:
                    self.restoring = False
                    # Catch a loss between the last join and rearming the reader.
                    if self.state == "connected":
                        self.status()

    def _dispose(self, quiet=False):
        socket = self.socket
        self.socket = self.since = None
        self.rooms.clear()
        self._detach(socket)
        if socket is not None:
            try:
                socket.disconnect()
            except Exception:
                if not quiet:
                    raise NetworkError("Breeze WebSocket disconnect failed.") from None

    def close(self):
        with self.lock:
            self.ticks.clear_watches()
            self.cancel.set()
            self.policy = None
            self.state = "disconnected"
            self._dispose()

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
            router = self.ticks if feed == "quote" else self.depth
            sessions = {name: live_candles.session(client, name) for name in labels} if join and feed == "quote" else {}
            changed = {}
            for name in labels:
                token = tokens[name] if name in tokens else known[name]
                if join:
                    if token not in self.rooms:
                        router.add(token, name, sessions.get(name))
                        try:
                            self.emit("join", token)
                        except BaseException:
                            router.remove(token)
                            raise
                        self.rooms[token] = {}
                        changed[name] = token
                    else:
                        router.add(token, name)
                    self.rooms[token][name] = None
                elif token in self.rooms:
                    self.emit("leave", token)
                    router.remove(token)
                    del self.rooms[token]
                    changed[name] = token
            return changed

    def connect(self, client, timeout, auto_reconnect, retries, delay):
        with self.lock:
            current = self.status()
            if current["connected"] or self.state == "reconnecting":
                return current
            self.close()
            self.cancel = Event()
            self._open(client, timeout)
            if auto_reconnect:
                self.policy = (client, timeout, retries, delay)
            return self.status()

    def _open(self, client, timeout):
        try:
            self.socket = _new_socket(timeout)
            self._attach(self.socket)
            self.socket.connect(self.notifications.url if self.notifications else MARKET_URL,
                                auth=_auth(client._session),
                                headers={"User-Agent": "python-socketio[client]/socket"},
                                transports=["websocket"], wait_timeout=timeout)
            if self.lost.is_set() or not self.socket.connected:
                raise NetworkError("Breeze WebSocket connection was not established.")
            self.since = _now()
            self.generation += 1
            self.state = "connected"
        except BaseException as error:
            self._dispose(quiet=True)
            self.state = "failed"
            if isinstance(error, BreezeXError) or not isinstance(error, Exception):
                raise
            raise NetworkError("Breeze market WebSocket handshake failed.") from None


class StreamMixin(LiveIndicatorMixin):
    def get_live_candles(self, tradingsymbol, timeframe=1, *, completed_only=False):
        """Current session OHLC from observed quotes. Return a private DataFrame."""
        minutes = live_candles.timeframe(timeframe)
        if type(completed_only) is not bool:
            raise ValidationError("completed_only must be boolean.")
        router = self._stream.ticks
        name = normalize(tradingsymbol)
        with router.condition:
            now = _now()
            book = router.candles.get(router.tokens.get(name))
            if book is None or router.socket is None or not router.socket.connected:
                raise ValidationError("Subscribe to the quote feed for this instrument first.")
            snapshot = book.snapshot(now)
            ignored = book.ignored
        result = live_candles.frame(snapshot, now, minutes, completed_only)
        result.attrs.update(trading_symbol=name, timeframe_minutes=minutes, ignored_ticks=ignored)
        return result


    def get_live_freshness(self, names=None, *, feed="quote", max_age_seconds=5,
                           max_exchange_age_seconds=None):
        """Report local receipt age for requested names or all active aliases on a feed."""
        if feed not in ("quote", "depth"):
            raise ValidationError("Use quote or depth.")
        limits = [max_age_seconds]
        if max_exchange_age_seconds is not None:
            limits.append(max_exchange_age_seconds)
        if any(type(x) not in (int, float) or not 0 <= x < float("inf") for x in limits):
            raise ValidationError("Use finite nonnegative age limits in seconds.")
        stream = self._stream
        router = stream.ticks if feed == "quote" else stream.depth
        with stream.lock:
            return router.freshness(names, max_age_seconds, max_exchange_age_seconds,
                                    stream.status()["status"])

    def get_cached_tick(self, tradingsymbol, *, max_age_seconds=None):
        """Copy the latest received quote or return None immediately."""
        return self._stream.ticks.cached([tradingsymbol], max_age_seconds)[tradingsymbol]

    def get_cached_ltp(self, tradingsymbol, *, max_age_seconds=None):
        """Read one streamed price without waiting or fetching."""
        return self._stream.ticks.cached([tradingsymbol], max_age_seconds, prices=True)[tradingsymbol]

    def get_cached_ltp_data(self, names, *, max_age_seconds=None):
        """Read a batch at one instant, preserving input keys and missing values."""
        if isinstance(names, str):
            names = [names]
        return self._stream.ticks.cached(names, max_age_seconds, prices=True)

    def get_cached_depth(self, tradingsymbol, *, levels=5, max_age_seconds=None):
        """Return a private DataFrame of the latest book, or None on a cache miss."""
        if type(levels) is not int or not 1 <= levels <= 5:
            raise ValidationError("Use an integer from 1 to 5 for levels.")
        snapshot = self._stream.depth.cached([tradingsymbol], max_age_seconds)[tradingsymbol]
        return depth.to_frame(snapshot, levels) if snapshot is not None else None

    def clear_live_cache(self, *, feed=None):
        """Clear stored values without changing subscriptions and return the count."""
        if feed not in (None, "quote", "depth"):
            raise ValidationError("Use quote, depth or None.")
        return sum(router.clear_cache() for router in (self._stream.ticks, self._stream.depth)
                   if feed is None or router.feed == feed)


    def set_depth_callback(self, callback):
        """Receive whole depth snapshots on a dedicated worker, or disable with None."""
        self._stream.depth.set_callback(callback)

    def wait_for_depth(self, tradingsymbol=None, *, timeout=10):
        """Wait for the next subscribed depth snapshot. None means timeout."""
        self._stream.require_connection()
        return self._stream.depth.wait(tradingsymbol, timeout)

    def get_live_depth(self, tradingsymbol, *, levels=5, timeout=10):
        """Return up to levels rows from the next depth message, or None on timeout."""
        if type(levels) is not int or not 1 <= levels <= 5:
            raise ValidationError("Use an integer from 1 to 5 for levels.")
        snapshot = self.wait_for_depth(tradingsymbol, timeout=timeout)
        return depth.to_frame(snapshot, levels) if snapshot is not None else None

    def get_depth_stats(self):
        """Cumulative depth message and callback counters for this client."""
        with self._stream.depth.condition:
            return self._stream.depth.stats.copy()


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


    def ws_connect(self, *, timeout=10, auto_reconnect=False, max_retries=5, retry_delay=1):
        """Connect the market feed. Repeated calls reuse a healthy socket."""
        if type(timeout) not in (float, int) or not 0 < timeout <= 120:
            raise ValidationError("Use a WebSocket timeout above 0 and up to 120 seconds.")
        if type(auto_reconnect) is not bool:
            raise ValidationError("auto_reconnect must be boolean.")
        if type(max_retries) is not int or not 1 <= max_retries <= 20:
            raise ValidationError("Use 1 to 20 reconnect attempts.")
        if type(retry_delay) not in (float, int) or not 0 < retry_delay <= 30:
            raise ValidationError("Use a retry delay above 0 and up to 30 seconds.")
        return self._stream.connect(self, timeout, auto_reconnect, max_retries, retry_delay)

    def get_ws_status(self):
        """Read local transport status without a REST request."""
        return self._stream.status()

    def is_ws_connected(self):
        return self.get_ws_status()["connected"]

    def ws_disconnect(self):
        """Close this client's market feed, retaining its REST session."""
        self._stream.close()
