"""Offline PAPER execution journal and JSON Lines export."""
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from .check_strategy_execution import simulation
else:
    from check_strategy_execution import simulation


def main():
    with simulation() as (bot, client, step), TemporaryDirectory() as root:
        bot.start()
        for minute, price in enumerate((101, 102, 99)):
            step(minute, price)
        bot.stop()
        for row in bot.get_execution_journal("trend"):
            print(row["sequence"], row["action"], row["status"], row.get("fill_price", row.get("reason")))
        path = Path(root) / "fills.jsonl"
        if bot.export_execution_journal(path, "trend", status="FILLED") != 2:
            raise AssertionError("Expected two PAPER fills")


if __name__ == "__main__":
    main()
