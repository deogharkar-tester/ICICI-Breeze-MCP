"""Local setup. Keep credentials outside the project."""
import json
import os
from getpass import getpass
from tempfile import NamedTemporaryFile

from breezex.config import load, names, path

if __name__ == "__main__":
    os.umask(0o077)
    path.parent.mkdir(parents=True, exist_ok=True)
    values = json.loads(path.read_text()) if path.exists() else {}
    for name in names:
        if name in values and name != names[-1]:
            continue
        value = getpass(name + " (hidden): ").strip()
        if not value:
            raise SystemExit("Empty input. Nothing saved.")
        values[name] = value
    with NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        json.dump(values, f)
    os.replace(f.name, path)
    print("Saved locally. Restart the Breeze MCP server to reload.")
