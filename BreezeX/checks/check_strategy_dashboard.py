"""Create a standalone dashboard from offline PAPER activity."""
from pathlib import Path
from tempfile import mkdtemp

if __package__:
    from .check_strategy_execution import simulation
else:
    from check_strategy_execution import simulation


def demo(path):
    with simulation() as (bot, client, step):
        bot.set_auto_protection("trend", stoploss=5)
        bot.create_strategy("Index watch", "NIFTY", exchange="INDEX")
        bot.start()
        bot.pause("Index watch")
        for minute, price in enumerate((101, 102, 95)):
            step(minute, price)
        snapshot = bot.get_strategy_dashboard()
        print(snapshot["summary"])
        if snapshot["summary"]["fills"] != 2 or bot.get_strategy_runtime("trend")["polls"] != 3:
            raise AssertionError("Unexpected PAPER statistics")
        print(bot.export_strategy_dashboard(path))


if __name__ == "__main__":
    demo(Path(mkdtemp(prefix="breezex-")) / "dashboard.html")
