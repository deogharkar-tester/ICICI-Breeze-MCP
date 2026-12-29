"""Offline reconnect and missed-fill demonstration with broker writes mocked."""
from time import monotonic, sleep

if __package__:
    from .check_strategy_modes import broker
else:
    from check_strategy_modes import broker


def reconnect(client):
    old = client._stream.socket
    old.connected = False
    deadline = monotonic() + 2
    while not client.get_ws_status()["connected"]:
        if monotonic() > deadline:
            raise AssertionError("Mock stream failed to reconnect")
        sleep(.005)
    assert client._stream.socket is not old


def main():
    with broker() as (bot, client, step, state):
        bot.start()
        step(0, 101)
        state.fill("1")
        reconnect(client)
        assert step(1, 101)["trigger"] == "ORDER_UPDATE"
        print(bot.get_reconciliation_status("trend"))
        state.net = 3
        reconnect(client)
        assert step(2, 99) is None and len(state.calls) == 1
        print(bot.get_reconciliation_status("trend"))


if __name__ == "__main__":
    main()
