"""Per-client authentication state."""
from threading import RLock
from .requests import RequestPolicy

# Preserve the original import paths for existing callers.
from .exceptions import (AuthenticationError, BreezeXError, ConfigurationError,
                         NetworkError, RateLimitError, SessionExpiredError, rejection)


class Session:
    def __init__(self, values, policy=RequestPolicy()):
        self.policy = policy
        if not all(isinstance(v, str) and v.strip() and v.isprintable() for v in values):
            raise ConfigurationError("Supply a Breeze key, secret and login token together.")
        self.values = tuple(v.strip() for v in values)
        self.token = None
        self.exit_requests = {}
        self.order_exchanges = {}  # Read routing survives cancellation and uncertain writes.
        self.live_orders = {}  # Confirmed submissions for this session, guarded by lock.
        self.lock = RLock()
