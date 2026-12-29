"""Size and protect a synthetic PAPER entry using a named reservation."""
if __package__:
    from .check_strategy_execution import simulation
else:
    from check_strategy_execution import simulation


def main():
    with simulation() as (bot, client, step):
        bot.clear_auto_execution("trend")
        client.allocate_capital("trend", 50000, total_capital=100000, mode="PAPER")
        client.allocate_capital("other", 30000, mode="PAPER")
        bot.set_auto_execution("trend", client, allocation_percent=50, risk_percent=1)
        bot.set_auto_protection("trend", stoploss=5)
        print(bot.preview_auto_quantity("trend", entry_price=101))
        bot.start()
        entry = step(0, 101)["execution"]
        client.allocate_capital("trend", 25000, mode="PAPER")
        exit_order = step(1, 96)["execution"]
        next_entry = step(2, 102)["execution"]
        for order in (entry, exit_order, next_entry):
            print(order["action"], order["status"], order["quantity"])
        if [order["quantity"] for order in (entry, exit_order, next_entry)] != [50, 50, 25]:
            raise AssertionError("Unexpected position sizes")


if __name__ == "__main__":
    main()
