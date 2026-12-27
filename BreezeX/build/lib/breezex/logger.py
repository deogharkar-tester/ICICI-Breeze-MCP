"""Opt-in diagnostics. Only log fixed events and non-sensitive metadata."""
import logging
from logging.handlers import TimedRotatingFileHandler
import os
from pathlib import Path
from threading import RLock

from .exceptions import ConfigurationError

_lock = RLock()
_log = None


class _DailyFile(TimedRotatingFileHandler):
    def _open(self):
        def private_open(path, flags):
            return os.open(path, flags, 0o600)
        return open(self.baseFilename, self.mode, encoding="utf-8", opener=private_open)


def configure_logging(*, level="INFO", log_dir=None, console=False, backup_count=7):
    """Replace process-wide BreezeX logging. Rotation uses local midnight."""
    global _log
    if not isinstance(level, str) or level.upper() not in ("DEBUG", "INFO", "WARNING", "ERROR"):
        raise ConfigurationError("Use DEBUG, INFO, WARNING or ERROR.")
    if type(backup_count) is not int or backup_count < 1:
        raise ConfigurationError("Keep at least one daily log backup.")
    directory = Path.home() / ".breezex" / "logs" if log_dir is None else Path(log_dir).expanduser()
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    with _lock:
        logger = logging.Logger("breezex", level.upper())
        logger.propagate = False
        try:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            handler = _DailyFile(directory / "breezex.log", when="midnight",
                                 backupCount=backup_count, encoding="utf-8")
        except OSError:
            raise ConfigurationError("Cannot open the BreezeX log directory or file.") from None
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        if console:
            stream = logging.StreamHandler()
            stream.setFormatter(formatter)
            logger.addHandler(stream)
        disable_logging()
        _log = logger


def disable_logging():
    """Close only BreezeX outputs and stop recording events."""
    global _log
    with _lock:
        if _log is not None:
            for handler in _log.handlers:
                handler.close()
            _log = None


def _event(level, template, *args):
    # Call sites must never pass request/response content or exception text.
    with _lock:
        if _log is not None:
            _log.log(level, template, *args)
