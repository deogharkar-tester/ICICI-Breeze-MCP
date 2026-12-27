"""Shared, on-demand instrument cache. No background worker or broker login."""
from contextlib import contextmanager
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import json
from logging import INFO, WARNING
import os
from pathlib import Path
from .trading_calendar import IST, cache_day

from .exceptions import InstrumentMasterError
from .logger import _event




def cache_root(directory=None):
    return (Path(directory).expanduser() if directory is not None else
            Path.home() / ".breezex/instruments").resolve()


@contextmanager
def writer_lock(root):
    """Serialize refreshes across processes. The OS releases locks on exit."""
    try:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name == "nt":
            import msvcrt
            with (root / ".refresh.lock").open("a+b") as stream:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
                yield
        else:
            import fcntl
            fd = os.open(root, os.O_RDONLY)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                yield
            finally:
                os.close(fd)
    except OSError:
        raise InstrumentMasterError("Cannot access the instrument cache.") from None


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _valid_legacy(path, expected):
    # Pre-0.2.2 manifests lack checksums. Check both the schema and record count.
    from .instrument_master import REQUIRED
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        header = next(reader, [])
        fields = [key.lower() for key in header]
        if not REQUIRED.issubset(fields):
            return False
        count = 0
        for row in reader:
            if len(row) != len(header):
                return False
            count += 1
        return count == expected


def _read(root, manifest):
    from .instrument_master import SOURCE, FILES
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        if data["source"] != SOURCE:
            return None
        stamp = datetime.fromisoformat(data["downloaded_utc"])
        if stamp.tzinfo is None or stamp > datetime.now(timezone.utc):
            return None
        directory = Path(data["nse"]["path"]).parent
        if directory.parent != root or not directory.name.startswith("snapshot-"):
            return None
        for segment in FILES:
            item = data[segment]
            path = Path(item["path"])
            if (path != directory / (segment + ".csv") or path.resolve() != path
                    or not path.is_file() or type(item["rows"]) is not int or item["rows"] <= 0):
                return None
            datetime.fromisoformat(item["archive_timestamp"])
            if "sha256" in item:
                if checksum(path) != item["sha256"]:
                    return None
            elif not _valid_legacy(path, item["rows"]):
                return None
        return data
    except (ValueError, KeyError, TypeError, OSError, csv.Error, RuntimeError):
        return None


def _current(data, now):
    """A new cycle begins each scheduled trading day at 08:00 India time."""
    boundary = now.astimezone(IST).replace(hour=8, minute=0, second=0, microsecond=0)
    if boundary > now:
        boundary -= timedelta(days=1)
    while not cache_day(boundary.date()):
        boundary -= timedelta(days=1)
    return boundary <= datetime.fromisoformat(data["downloaded_utc"]) <= now


def _status(data, state, error=None):
    return {**(data or {}), "status": state, "available": bool(data),
            "fresh": bool(data and _current(data, datetime.now(timezone.utc))), "error": error}


def _previous(root):
    try:
        candidates = sorted(root.glob("snapshot-*/published.json"),
                            key=lambda p: p.stat().st_mtime_ns, reverse=True)
        for path in candidates:
            data = _read(root, path)
            if data:
                return data
    except OSError:
        return None
    return None


def status(root):
    """Read status without performing a download."""
    data = _read(root, root / "metadata.json")
    if data:
        return _status(data, "cached" if _current(data, datetime.now(timezone.utc)) else "stale")
    previous = _previous(root)
    return _status(previous, "fallback" if previous else "unavailable")


def refresh(root, policy, force):
    from .instrument_master import _publish
    try:
        with writer_lock(root):
            data = _read(root, root / "metadata.json")
            if not force and data and _current(data, datetime.now(timezone.utc)):
                _event(INFO, "instrument cache hit")
                return _status(data, "cached")
            return _status(_publish(root, policy.timeout, policy.max_retries), "refreshed")
    except InstrumentMasterError as exc:
        fallback = _read(root, root / "metadata.json") or _previous(root)
        _event(WARNING, "instrument refresh failed status=%s fallback=%s", exc.status, bool(fallback))
        if fallback:
            return _status(fallback, "fallback", exc.status)
        raise
