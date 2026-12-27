"""Decode NSE and NFO 4.2! market depth events."""
from . import quotes
from .ticks import broker_time
from .trading_calendar import _now


def parse(packet, symbol):
    if len(packet) != 3 or not isinstance(packet[2], (tuple, list)) or not packet[2]:
        return None
    levels = []
    for index, row in enumerate(packet[2], start=1):
        if not isinstance(row, (list, tuple)) or len(row) != 8:
            return None
        bid, bid_qty, bid_orders, _, ask, ask_qty, ask_orders, _ = row
        book = quotes.top_of_book(dict(best_bid_price=bid, best_bid_quantity=bid_qty,
                                       best_offer_price=ask, best_offer_quantity=ask_qty))
        book["bid_orders"] = quotes._number(bid_orders, quantity=True)
        book["ask_orders"] = quotes._number(ask_orders, quantity=True)
        status = quotes.book_status(book)
        if status == "available" and None in (book["bid_orders"], book["ask_orders"]):
            status = "partial"
        levels.append(dict(level=index, status=status, **book))
    return dict(trading_symbol=symbol, token=packet[0], exchange_time=broker_time(packet[1]),
                received_at=_now(), levels=levels)


def to_frame(snapshot, levels):
    import pandas as pd
    frame = pd.DataFrame(snapshot["levels"][:levels]).astype({
        "bid": "Float64", "ask": "Float64", "spread": "Float64",
        "bid_quantity": "Int64", "ask_quantity": "Int64",
        "bid_orders": "Int64", "ask_orders": "Int64",
    })
    frame.insert(0, "trading_symbol", snapshot["trading_symbol"])
    frame.attrs.update({key: value for key, value in snapshot.items() if key != "levels"})
    frame.attrs["received_levels"] = len(snapshot["levels"])
    return frame
