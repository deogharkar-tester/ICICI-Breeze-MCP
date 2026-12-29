"""Replay a cooldown and a per-strategy entry limit without broker access."""
if __package__:
    from .check_strategy_execution import simulation
else:
    from check_strategy_execution import simulation


def main():
    with simulation() as (bot, client, step):
        bot.set_reentry_rules("trend", cooldown_seconds=120, max_trades=2)
        bot.start()
        outcomes = []
        for minute, price in enumerate([101, 99, 102, 103, 98, 104]):
            report = step(minute, price)["execution"]
            outcomes.append(report.get("reason", report["action"]))
            print(f"10:{minute:02d}", outcomes[-1], bot.get_reentry_status("trend")["trades_today"])
        if outcomes != ["ENTRY", "EXIT", "COOLDOWN", "ENTRY", "EXIT", "MAX_TRADES"]:
            raise AssertionError(outcomes)
        if client.get_net_quantity("RELIANCE", mode="PAPER"):
            raise AssertionError("Expected flat position")


if __name__ == "__main__":
    main()
