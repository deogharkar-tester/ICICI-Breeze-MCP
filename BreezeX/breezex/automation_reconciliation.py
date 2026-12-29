"""Read-only broker checks for current and disarmed LIVE bindings."""
from dataclasses import replace
from types import SimpleNamespace

from .automation_live import LiveExecution, connection_stamp
from .exceptions import BreezeXError, ValidationError
from .exits import _check_pending
from .instrument_frame import _frame


def restored_execution(client, saved):
    return LiveExecution(client, saved["quantity"], client._mode_generation,
                         entry_id=saved["entry_order_id"], held=saved["held_quantity"],
                         pending_id=saved["pending_order_id"], action=saved["pending_action"],
                         status="UNKNOWN" if saved["intent"] else saved["status"],
                         prior_orders=saved.get("prior_orders", frozenset()))


def compare(execution, definition, recovered, stamp):
    client = execution.client
    exchange = definition.exchange or "NSE"
    symbol = definition.symbol
    result = dict(status="CONFLICT", recovered=recovered, symbol=symbol,
                  order_id=execution.pending_id, held_quantity=execution.held, broker_quantity=None)
    if execution.status == "UNKNOWN":
        return dict(result, status="UNKNOWN"), None, None
    session = client._session
    try:
        with session.lock:
            updated, event = execution.refresh(definition, recovered=recovered)
            result.update(order_status=updated.status, held_quantity=updated.held)
            if updated.pending_id:
                return dict(result, status="PENDING"), None, None
            frame = _frame(client._instrument_dir)
            codes = frame.loc[(frame.exchange == exchange) & (frame.trading_symbol == symbol),
                              "stock_code"].unique()
            if len(codes) != 1:
                raise ValidationError("Cannot identify a unique broker instrument.")
            order = SimpleNamespace(stock_code=codes[0], exchange=exchange, tradingsymbol=symbol)
            _check_pending(client, session, order)
            if updated.held or execution.pending_id:
                expected = execution.prior_orders
                if event and event["filled_quantity"]:
                    expected = expected | {execution.pending_id}
                if updated._traded_orders(order) != expected or (
                        updated.held and updated.entry_id not in expected):
                    raise ValidationError("Broker trades differ from strategy history.")
            result["broker_quantity"] = client.get_net_quantity(symbol, exchange=exchange, mode="LIVE")
            if result["broker_quantity"] != updated.held:
                raise ValidationError("Broker position differs from strategy quantity.")
            if session is not client._session or execution.generation != client._mode_generation:
                raise ValidationError("Session changed during reconciliation.")
            if not recovered and (not stamp or connection_stamp(client) != stamp):
                return dict(result, status="DISCONNECTED"), None, None
            return dict(result, status="MATCHED"), replace(updated, connection=stamp), event
    except ValidationError as error:
        return dict(result, reason=str(error)), None, None
    except BreezeXError as error:
        return dict(result, status="UNAVAILABLE", reason=type(error).__name__), None, None
