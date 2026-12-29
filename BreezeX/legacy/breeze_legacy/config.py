"""Local setup. Keep credentials outside the project."""
import json
import os
from pathlib import Path

path = Path.home() / ".config/icici-breeze/credentials.json"
names = ("BREEZE_API_KEY", "BREEZE_API_SECRET", "BREEZE_SESSION_TOKEN")


def load():
    if path.exists():
        if path.stat().st_mode & 0o077:
            raise PermissionError("Restrict the Breeze credentials file to mode 600.")
        values = json.loads(path.read_text())
        for name in names:
            os.environ.setdefault(name, values[name])


