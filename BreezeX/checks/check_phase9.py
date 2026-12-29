"""Run all offline Phase 9 demonstrations with the current interpreter."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def main():
    checks = sorted(Path(__file__).resolve().parent.glob("check_backtest_*.py"))
    if len(checks) < 19:
        raise RuntimeError("Phase 9 check scripts are missing.")
    with TemporaryDirectory() as folder:
        for check in checks:
            args = [sys.executable, "-B", str(check)]
            if check.stem == "check_backtest_charts":
                args.append(str(Path(folder) / "dashboard.html"))
            proc = subprocess.run(args, cwd=folder, capture_output=True, text=True, timeout=180)
            if proc.returncode:
                raise RuntimeError(f"{check.name} failed\n{proc.stdout}\n{proc.stderr}")
            print("PASS", check.stem, flush=True)
        page = (Path(folder) / "dashboard.html").read_text(encoding="utf-8")
        if page.count("<svg ") != 3:
            raise AssertionError("Incomplete dashboard")
    print(f"PASS all {len(checks)} Phase 9 demonstrations")


if __name__ == "__main__":
    main()
