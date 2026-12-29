"""Signed weighted-average accounting for simulated and broker executions."""
from decimal import Decimal, localcontext


def apply_fill(costs, realized, key, delta, price):
    """Apply one signed execution. Callers provide fills in execution order."""
    old, average = costs.get(key, (0, Decimal(0)))
    net = old + delta
    with localcontext() as context:
        context.prec = 48
        closed, gain = 0, Decimal(0)
        if old * delta < 0:
            closed = min(abs(old), abs(delta))
            gain = (price - average) * closed * (1 if old > 0 else -1)
            realized[key] = realized.get(key, Decimal(0)) + gain
        if not net:
            costs.pop(key, None)
            return closed, gain
        if old * delta > 0:
            average = (average * old + price * delta) / net
        elif old * net <= 0:
            average = price
        costs[key] = net, average
        return closed, gain

def journal_fill(costs, realized, key, delta, price, when, order_id, execution_id):
    """Capture the same cost transition used by the P&L engine."""
    before, basis = costs.get(key, (0, None))
    closed, gain = apply_fill(costs, realized, key, delta, price)
    after, remaining_basis = costs.get(key, (0, None))
    if not closed:
        event = "ADD" if before else "OPEN"
    elif not after:
        event = "CLOSE"
    else:
        event = "REVERSE" if before * after < 0 else "PARTIAL_EXIT"
    return dict(timestamp=when, order_id=order_id, execution_id=execution_id,
                tradingsymbol=key[0], exchange=key[1], action="BUY" if delta > 0 else "SELL",
                quantity=abs(delta), execution_price=price, event=event, closed_quantity=closed,
                average_before=basis, net_quantity=after, average_after=remaining_basis,
                realized_pnl=gain)
