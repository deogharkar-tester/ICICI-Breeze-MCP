"""Bounded per-engine reuse of deterministic indicator results."""
from collections import OrderedDict
from threading import RLock

from .exceptions import ValidationError


def _key(mapping):
    if any(type(k) is not str or type(v) not in (int, float, str, bool, type(None))
           for k, v in mapping.items()):
        return None
    return tuple((k, type(v), v) for k, v in sorted(mapping.items()))


class IndicatorCache:
    def __init__(self):
        self.lock = RLock()
        self.entries = OrderedDict()
        self.max_entries = 32
        self.max_bytes = 32 * 1024 * 1024
        self.clear()

    def clear(self):
        with self.lock:
            self.entries.clear()
            self.size = 0
            self.counts = dict(hits=0, misses=0, incremental=0, bypasses=0, evictions=0)

    def configure(self, max_entries, max_bytes):
        if any(type(v) is not int or v < 0 for v in (max_entries, max_bytes)):
            raise ValidationError("Cache limits must be nonnegative integers.")
        with self.lock:
            self.max_entries, self.max_bytes = max_entries, max_bytes
            self.clear()

    def info(self):
        with self.lock:
            return dict(self.counts, entries=len(self.entries), bytes=self.size,
                        max_entries=self.max_entries, max_bytes=self.max_bytes)

    def run(self, frame, key, params, compute, extend):
        # Compare snapshots, never object identity or a probabilistic fingerprint.
        # Object values can compare equal across types or contain mutable objects.
        with self.lock:
            options, metadata = _key(params), _key(frame.attrs)
            if (not self.max_entries or not self.max_bytes or frame.empty
                    or options is None or metadata is None
                    or any(dtype.kind == "O" for dtype in frame.dtypes)):
                self.counts["bypasses"] += 1
                return compute(frame)
            token = key, options, metadata
            old = self.entries.get(token)
            result = None
            if old is not None:
                prior, cached, _ = old
                n = len(prior)
                if len(frame) >= n:
                    prefix = frame if len(frame) == n else frame.iloc[:n]
                    if prior.index.identical(prefix.index) and prior.equals(prefix):
                        if len(frame) == n:
                            self.entries.move_to_end(token)
                            self.counts["hits"] += 1
                            return cached.copy()
                        result = extend(cached, n)
            if result is None:
                self.counts["misses"] += 1
                result = compute(frame)
            else:
                self.counts["incremental"] += 1
            if old is not None:
                self.size -= self.entries.pop(token)[2]
            output_bytes = result.memory_usage(deep=True)
            size = int(frame.memory_usage(deep=True).sum() +
                       (output_bytes.sum() if result.ndim == 2 else output_bytes))
            if size <= self.max_bytes:
                while len(self.entries) >= self.max_entries or self.size + size > self.max_bytes:
                    self.size -= self.entries.popitem(last=False)[1][2]
                    self.counts["evictions"] += 1
                self.entries[token] = frame.copy(), result.copy(), size
                self.size += size
            return result
