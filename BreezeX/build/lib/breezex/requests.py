"""Bounded retry and shared rolling budgets for read-only Breeze requests."""
from collections import deque
from dataclasses import dataclass
from http.client import IncompleteRead
from math import isfinite
from ssl import SSLError
from threading import Lock
from itertools import count
from logging import DEBUG, INFO, WARNING, ERROR
from time import perf_counter
from .logger import _event
import time

from .exceptions import BreezeXError, ConfigurationError, NetworkError, RateLimitError


@dataclass(frozen=True)
class RequestPolicy:
    timeout: float = 15
    max_retries: int = 2

    def __post_init__(self):
        if type(self.timeout) not in (int, float) or not 0 < self.timeout <= 300:
            raise ConfigurationError("Use a socket timeout above 0 and at most 300 seconds.")
        if type(self.max_retries) is not int or not 0 <= self.max_retries <= 5:
            raise ConfigurationError("Use an integer retry count from 0 to 5.")


class RequestBudget:
    """One rolling budget across clients and threads in this process."""

    def __init__(self, minute=100, day=5000):
        self.minute, self.day = minute, day
        self.times = deque()
        self.lock = Lock()
        self.resume = 0

    def defer(self, seconds):
        with self.lock:
            self.resume = max(self.resume, time.monotonic() + seconds)

    def acquire(self):
        while True:
            with self.lock:
                now = time.monotonic()
                if now < self.resume:
                    raise RateLimitError("Breeze Retry-After period is still active.")
                while self.times and self.times[0] <= now - 86400:
                    self.times.popleft()
                if len(self.times) >= self.day:
                    raise RateLimitError("Local rolling 24-hour request limit reached.")
                if len(self.times) < self.minute or self.times[-self.minute] <= now - 60:
                    self.times.append(now)
                    return
                delay = self.times[-self.minute] + 60 - now
            _event(WARNING, "rate_limit wait_s=%.3f", delay)
            time.sleep(delay)


budget = RequestBudget()


_ids = count(1)


def run_read(policy, attempt, *, endpoint):
    request_id = next(_ids)
    start = perf_counter()
    attempts = 0
    try:
        for index in range(policy.max_retries + 1):
            budget.acquire()
            attempts += 1
            _event(DEBUG, "request id=%d endpoint=%s attempt=%d", request_id, endpoint, attempts)
            try:
                result = attempt()
            except SSLError:
                raise NetworkError("Breeze TLS connection failed.") from None
            except (TimeoutError, ConnectionError, IncompleteRead, NetworkError):
                if index == policy.max_retries:
                    raise NetworkError("Breeze read failed after all attempts.") from None
                delay = 0.5 * 2 ** index
                _event(WARNING, "retry id=%d endpoint=%s attempt=%d delay_s=%.1f",
                       request_id, endpoint, attempts, delay)
                time.sleep(delay)
                continue
            _event(INFO, "success id=%d endpoint=%s attempts=%d elapsed_ms=%.1f",
                   request_id, endpoint, attempts, (perf_counter() - start) * 1000)
            return result
    except Exception as exc:
        status = exc.status if isinstance(exc, BreezeXError) else (
            "network_error" if isinstance(exc, OSError) else "request_failed")
        _event(ERROR, "failure id=%d endpoint=%s attempts=%d status=%s elapsed_ms=%.1f",
               request_id, endpoint, attempts, status, (perf_counter() - start) * 1000)
        raise


def respect_retry_after(value):
    """Accept either a delay in seconds or an HTTP date."""
    if not isinstance(value, str):
        return
    from email.utils import parsedate_to_datetime
    try:
        seconds = float(value) if value.isdecimal() else parsedate_to_datetime(value).timestamp() - time.time()
        if isfinite(seconds) and seconds > 0:
            budget.defer(seconds)
    except (ValueError, TypeError, OverflowError, OSError):
        pass
