"""Read local credentials without exporting client secrets to the process."""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .exceptions import ConfigurationError

path = Path.home() / ".config/icici-breeze/credentials.json"
names = ("BREEZE_API_KEY", "BREEZE_API_SECRET", "BREEZE_SESSION_TOKEN")


def read_file():
    try:
        with path.open() as stream:
            if os.fstat(stream.fileno()).st_mode & 0o077:
                raise ConfigurationError("Restrict the Breeze credentials file to mode 600.")
            values = json.load(stream)
            return tuple(values[name] for name in names)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        if isinstance(exc, ConfigurationError):
            raise
        raise ConfigurationError("Missing or unreadable Breeze credentials file.") from None


def resolve():
    if all(name in os.environ for name in names):
        return tuple(os.environ[name] for name in names)
    return tuple(os.getenv(name, value) for name, value in zip(names, read_file()))


def load():
    """Compatibility entry point for the standalone MCP process."""
    for name, value in zip(names, resolve()):
        os.environ.setdefault(name, value)


def save(values):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            json.dump(dict(zip(names, values, strict=True)), stream)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
