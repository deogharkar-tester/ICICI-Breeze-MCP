"""Replay an intraday PAPER loss breach and a blocked re-entry."""
if __package__:
    from .check_strategy_execution import simulation
else:
    from check_strategy_execution import simulation


def main():
    with simulation() as (bot, client, step):
        bot.set_portfolio_risk(client, max_loss=1000, max_positions=2)
        bot.set_strategy_risk("trend", max_loss=10, exit_on_breach=True)
        bot.start()
        for minute, price in enumerate([105, 100, 106]):
            event = step(minute, price)
            print(event["trigger"], event["execution"]["status"], event["execution"].get("reason"))
        status = bot.get_risk_status("trend")
        print("Gross P&L", status["gross_pnl"], "Daily lock", status["breach"])
        if status["gross_pnl"] != -10 or event["execution"]["reason"] != "STRATEGY_MAX_LOSS":
            raise AssertionError(status)


if __name__ == "__main__":
    main()
