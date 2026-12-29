"""Offline LIVE-path simulation. Synthetic credentials, blocked sockets and mocked broker writes."""
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

from breezex import api
if __package__:
    from .check_strategy_execution import simulation
else:
    from check_strategy_execution import simulation


@contextmanager
def broker():
    state = SimpleNamespace(net=0, orders=[], trades=[], details={}, calls=[])

    def read(session, method, *args, **kwargs):
        if method is api.orders:
            rows = state.orders
        elif method is api.positions:
            if state.net and state.calls and state.calls[0].exchange == "NFO":
                order = state.calls[0]
                rows = [dict(stock_code=order.stock_code, product_type=order.product_type, exchange_code="NFO",
                             expiry_date=order.expiry.isoformat(), right=order.right, strike_price=order.strike,
                             quantity=state.net, action="BUY")]
            else:
                rows = [dict(stock_code="RELIND", product_type="cash", exchange_code="NSE",
                             quantity=state.net, action="BUY")] if state.net else []
        elif method is api.query and args[0] == "order":
            rows = [state.details[kwargs["order_id"]]]
        elif method is api.query and args[0] == "trades":
            rows = [row for row in state.trades if kwargs.get("order_id", row["order_id"]) == row["order_id"]]
        else:
            raise AssertionError("Unexpected broker operation")
        return {"data": rows}

    def write(session, order):
        state.calls.append(order)
        oid = str(len(state.calls))
        state.details[oid] = dict(order_id=oid, exchange_code=order.exchange, status="OPEN",
                                  quantity=order.quantity, pending_quantity=order.quantity)
        return oid

    def fill(oid, units=None):
        order = state.calls[int(oid)-1]
        n = order.quantity if units is None else units
        state.net += n if order.transaction_type == "BUY" else -n
        status = "FILLED" if n == order.quantity else "PARTIALLY EXECUTED AND CANCELLED"
        state.details[oid].update(status=status, executed_quantity=n, pending_quantity=0,
                                  cancelled_quantity=order.quantity-n)
        state.trades.append(dict(order_id=oid, stock_code=order.stock_code, exchange_code=order.exchange,
                                 action=order.transaction_type, executed_quantity=n, quantity=n,
                                 execution_price=order.price, average_cost=order.price))

    state.fill = fill
    with (simulation() as (bot, client, step), patch("breezex.api.call", side_effect=read),
          patch("breezex.api.session_key", return_value="offline"),
          patch("breezex.requests.budget.acquire"),
          patch("breezex.stream._new_socket", side_effect=lambda timeout: Mock(connected=True)),
          patch("breezex.stream._auth", return_value={}),
          patch("breezex.placement.submit", side_effect=write),
          patch("breezex.placement.squareoff", side_effect=write)):
        bot.clear_auto_execution("trend")
        client.set_trading_mode("LIVE", confirm_live=True)
        client.ws_connect(auto_reconnect=True, retry_delay=0.01)
        bot.set_auto_execution("trend", client, quantity=2, mode="LIVE", confirm_live=True)
        try:
            yield bot, client, step, state
        finally:
            client.ws_disconnect()


def main():
    with broker() as (bot, client, step, state):
        bot.start()
        for minute, price in enumerate([101, 101, 99, 99]):
            result = step(minute, price)["execution"]
            print("SIMULATED", result["action"], result["status"])
            if result["status"] == "SUBMITTED":
                state.fill(result["order_id"])
        if len(state.calls) != 2 or state.net or client._stream.ticks.paper.orders:
            raise AssertionError("Unexpected order state")


if __name__ == "__main__":
    main()
