"""Run the offline options strategy demonstrations from outside the project directory."""
from pathlib import Path
import os
import subprocess
import sys
from tempfile import TemporaryDirectory


def main():
    folder = Path(__file__).resolve().parent
    checks = sorted(folder.glob("check_option_strategy_*.py"))
    expected = {p.name.replace("test_", "check_", 1) for p in (folder.parent / "tests").glob("test_option_strategy_*.py")}
    missing = expected.difference(p.name for p in checks)
    if missing or len(checks) < 34:
        raise RuntimeError(f"Incomplete strategy checks ({len(checks)} present, missing {sorted(missing)})")
    with TemporaryDirectory() as root:
        for script in checks:
            result = subprocess.run([sys.executable, "-B", str(script)], cwd=root,
                                    env=dict(os.environ, TMPDIR=root, TEMP=root, TMP=root, PYTHONOPTIMIZE="0"),
                                    capture_output=True, text=True, timeout=90)
            if result.returncode:
                raise RuntimeError(f"{script.name} failed\n{result.stdout}\n{result.stderr}")
            print("PASS", script.stem, flush=True)
    print(f"PASS all {len(checks)} Phase 11 demonstrations")


if __name__ == "__main__":
    main()
