"""Run PAPER entry and protective exit alerts without network access."""
if __package__:
    from .check_strategy_execution import simulation
else:
    from check_strategy_execution import simulation


def main():
    with simulation() as (bot, _, step):
        bot.set_auto_protection("trend", stoploss=5)
        received = []
        token = bot.subscribe_strategy_alerts(received.append, name="trend", events="EXECUTION",
                                              statuses="FILLED", mode="PAPER")
        try:
            bot.start()
            for minute, price in enumerate((101, 102, 95)):
                step(minute, price)
            if not bot.flush_strategy_alerts(token) or [r["action"] for r in received] != ["ENTRY", "EXIT"]:
                raise AssertionError("Expected an entry and protective exit")
            for row in received:
                print(row["name"], row["trigger"], row["action"], row["status"], row["fill_price"])
            print(bot.get_strategy_alert_status(token))
        finally:
            bot.unsubscribe_strategy_alerts(token)


if __name__ == "__main__":
    main()
