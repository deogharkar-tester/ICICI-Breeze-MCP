"""Run explicitly with Python -I. Requires the published BreezeX 0.7.0 wheel."""
import hashlib, inspect, os, sys, tempfile, time, zipfile
from pathlib import Path
from queue import Queue
from threading import Event
from unittest.mock import patch

import pandas as pd

S, N = "RELIANCE", "NIFTY"
rate = dict(risk_free_rate=0.06)
passed, failed = set(), set()


def check(ok):
    if not ok:
        raise ValueError("Unexpected result")


def call(name, *args, test=lambda x: x is not None, **kwargs):
    try:
        value = getattr(client, name)(*args, **kwargs)
        check(test(value))
    except Exception as exc:
        failed.add(name)
        print("FAIL", name, type(exc).__name__, flush=True)
        return None
    passed.add(name)
    print("PASS", name, flush=True)
    return value


def action(name, *args, **kwargs):
    call(name, *args, test=lambda x: True, **kwargs)
    check(name not in failed)


def frame(x):
    return isinstance(x, pd.DataFrame) and not x.empty


def history(x):
    return (frame(x) and x.timestamp.is_monotonic_increasing
            and x.timestamp.is_unique and (x.high >= x.low).all()
            and (x.close > 0).all())


def reads():
    call("download_instrument_master")
    for name in ("refresh_instruments", "get_instrument_status"):
        call(name, test=lambda x: x["fresh"],
             **({"force": False} if name == "refresh_instruments" else {}))
    code = call("get_stock_code", S)
    call("get_trading_symbol", code, test=lambda x: x == S)
    call("search_instrument", S, "NSE", series="EQ", test=frame)
    call("get_instrument_token", S, test=bool)
    call("get_ws_token", S, test=lambda x: "!" in x)
    call("get_ws_tokens", [S, N], test=lambda x: S in x and N in x)
    call("get_holidays", test=lambda x: isinstance(x, dict))
    day = call("get_previous_trading_day")
    nxt = call("get_next_trading_day")
    call("is_trading_day", day, test=bool)
    call("is_market_open", test=lambda x: isinstance(x, bool))
    call("get_trading_days_between", day, nxt,
         test=lambda x: x[0] == day and x[-1] == nxt)
    for name in ("get_funds", "get_margins", "get_positions",
                 "get_holdings", "get_orderbook"):
        call(name, test=lambda x: isinstance(x, (dict, list, pd.DataFrame)))
        time.sleep(1)
    call("get_quote", S, test=lambda x: float(x["ltp"]) > 0)
    call("get_advanced_quote", S, test=lambda x: x["ltp"] > 0)
    call("get_quotes_df", [S, N], test=lambda x: len(x) == 2 and (x.ltp > 0).all())
    call("get_ltp_report", [S, N], test=lambda x: all(x[k]["status"] == "ok" for k in (S, N)))
    call("get_market_depth", S, test=frame)
    call("get_historical_data", N, "INDEX", "60", test=history)
    call("get_long_term_historical_data", N, "INDEX", "5", day, day,
         test=lambda x: history(x) and x.timestamp.dt.date.eq(day).all())
    d = os.getenv("EXPIRED_DAY", "2026-12-22")
    symbol = os.getenv("EXPIRED_SYMBOL", "NIFTY 22 DEC 2026 25300 CE")
    call("get_expired_historical_data", symbol, "5", d, d, test=history)


def options():
    dates = call("get_expiry_date", N, test=bool)
    call("get_weekly_expiry", N, test=bool)
    call("get_monthly_expiry", N, test=bool)
    call("get_days_to_expiry", N, test=lambda x: x >= 0)
    call("get_future_script", N, test=bool)
    call("get_lot_size", N, test=lambda x: x > 0)
    call("get_available_strikes", N, test=bool)
    call("get_strike_interval", N, test=lambda x: x > 0)
    prices = call("get_ltp_data", N, test=lambda x: x[N] > 0)
    if prices:
        spot = prices[N]
        k = call("get_nearest_strike", N, spot)
        call("get_option_symbol", N, 0, k, "CE", test=bool)
        for kind in ("ATM", "ITM", "OTM"):
            call(kind + "_Strike_Selection", N, spot_price=spot, test=lambda x: bool(x[0] and x[1]))
    expiry = dates[0] if dates else 0
    valid = lambda x: frame(x[1]) and x[0] in x[1]["Strike Price"].values
    call("get_option_chain", N, "INDEX", expiry, 3, test=valid)
    pair = call("get_advanced_option_chain", N, expiry=expiry, test=valid)
    for name, key in (("pcr", "oi_pcr"), ("max_pain", "max_pain")):
        ok = lambda x: x[key] is not None and x[key] >= 0
        call("get_" + name, N, expiry=expiry, test=ok)
        if pair:
            call("calculate_" + name, pair[1], test=ok)
    for kind, col in (("iv", "CE IV"), ("greeks", "CE Delta")):
        ok = lambda x: frame(x) and x[col].notna().any()
        call("get_" + kind + "_chain", N, expiry=expiry, num_strikes=5, test=ok, **rate)
        if pair:
            df = call("calculate_" + kind + "_chain", pair[1], test=ok, **rate)
            if kind == "greeks" and df is not None:
                call("select_by_delta", df, "CE", 0.5, test=lambda x: x["strike"] > 0)
    if pair:
        atm, chain = pair
        premium = float(chain.loc[chain["Strike Price"] == atm, "CE LTP"].iloc[0])
        spot, exp = chain.attrs["spot"], chain.attrs["expiry"]
        call("calculate_iv", spot, atm, premium, "CE", exp, test=lambda x: x > 0, **rate)
        call("calculate_greeks", spot, atm, "CE", exp, option_price=premium,
             test=lambda x: 0 <= x["delta"] <= 1, **rate)


def stream():
    tick, depth = Event(), Event()
    try:
        action("set_tick_callback", lambda x: tick.set())
        action("set_depth_callback", lambda x: depth.set())
        check(call("ws_connect", test=lambda x: x["connected"]))
        call("is_ws_connected", test=bool)
        call("get_ws_status", test=lambda x: x["connected"])
        action("ws_subscribe", S)
        action("ws_subscribe", S, feed="depth")
        call("get_ws_subscriptions", test=lambda x: S in x["quote"] and S in x["depth"])
        call("wait_for_tick", S, test=lambda x: x["ltp"] > 0)
        call("wait_for_depth", S)
        call("get_live_ltp", S, test=lambda x: x > 0)
        call("get_live_depth", S, test=frame)
        call("get_cached_tick", S)
        call("get_cached_ltp", S, test=lambda x: x > 0)
        call("get_cached_ltp_data", [S], test=lambda x: x[S] > 0)
        call("get_cached_depth", S, test=frame)
        call("get_live_candles", S, test=frame)
        call("get_live_freshness", [S], test=lambda x: x[S]["is_fresh"])
        call("get_tick_stats", test=lambda x: x["received"] > 0)
        call("get_depth_stats", test=lambda x: x["received"] > 0)
        for name, event in (("set_tick_callback", tick), ("set_depth_callback", depth)):
            if not event.wait(2):
                failed.add(name)
        action("ws_unsubscribe", S)
        action("ws_unsubscribe_all")
    finally:
        call("ws_disconnect", test=lambda _: not client.is_ws_connected())
        call("clear_live_cache", test=lambda _: client.get_cached_tick(S) is None)


def paper():
    check(client.get_trading_mode() == "PAPER" and not client.is_ws_connected())
    tick = call("get_tick_size", S, test=lambda x: x > 0)
    quote = call("get_ltp_data", S, test=lambda x: x[S] > 0)
    check(tick and quote)
    p = call("round_to_tick_size", quote[S], tick, test=lambda x: x > 0)
    def price(n):
        return client.round_to_tick_size(p + n * tick, tick)
    print("Paper reference", S, p)
    buy = dict(exchange="NSE", transaction_type="BUY", quantity=3,
               order_type="LIMIT", price=price(-1))
    sell = dict(exchange="NSE", transaction_type="SELL", quantity=3, paper_price=p)
    call("validate_order", S, **buy, test=lambda x: x.lot_size == 1)
    events = Queue()
    try:
        action("subscribe_order_updates", events.put, mode="PAPER")
        entry = call("place_order", S, **buy, paper_price=p, test=bool)
        check(entry)
        check(call("get_order_status", entry, test=lambda x: x == "OPEN"))
        action("modify_order", entry, price=p, paper_price=p)
        check(call("wait_for_order", entry, timeout=2, test=lambda x: x["filled_quantity"] == 3))
        call("get_execution_price", entry, test=lambda x: float(x) == p)
        stop = call("place_stoploss_order", S, **sell, trigger_price=price(-10), price=price(-11))
        target = call("place_target_order", S, **sell, target_price=price(10))
        check(stop and target)
        call("trailing_stoploss", stop, trail_amount=round(5*tick, 6), paper_price=p,
             test=lambda x: x == stop)
        call("get_paper_order", stop, test=lambda x: float(x["order"].trigger_price) == price(-5))
        action("cancel_order", target)
        check(call("get_order_status", target, test=lambda x: x == "CANCELLED"))
        check(call("cancel_all_orders", test=lambda x: x == [stop]))
        part = call("exit_position", S, quantity=1, price=p, paper_price=p)
        check(call("get_order_status", part, test=lambda x: x == "FILLED"))
        last = call("exit_all_positions", {S: p}, paper_prices={S: p}, test=lambda x: S in x)
        check(last)
        call("get_order_details", last[S], test=lambda x: x["filled_quantity"] == 2)
        call("get_tradebook", mode="PAPER", test=lambda x:
             x.quantity.tolist() == [3, 1, 2] and x.action.tolist() == ["BUY", "SELL", "SELL"])
        for _ in range(9):
            events.get(timeout=3)
        call("get_order_update_status", test=lambda x:
             x["received"] == 9 and not x["dropped"] and not x["callback_errors"])
    finally:
        action("unsubscribe_order_updates")


def main():
    global client
    wheel = Path(__file__).parent / "testpypi_dist/breezex-0.7.0-py3-none-any.whl"
    digest = "fbb8a1dcefcde7fdb2b9cbc5694f74c9a951a316c160c503fd97171892ca594b"
    if hashlib.sha256(wheel.read_bytes()).hexdigest() != digest:
        sys.exit("Unexpected wheel hash")
    if not os.getenv("BREEZE_SESSION_TOKEN"):
        sys.exit("Set BREEZE_SESSION_TOKEN for the renewal check")
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(wheel) as archive:
            archive.extractall(tmp)
        sys.path.insert(0, tmp)
        import breezex
        from breezex import BreezeX, placement
        check(Path(breezex.__file__).is_relative_to(tmp))
        methods = {n for n, f in inspect.getmembers(BreezeX, inspect.isfunction)
                   if not n.startswith("_")}
        with patch.object(placement, "_write", side_effect=RuntimeError("Blocked")) as write, \
             patch.object(placement, "HTTPSConnection", side_effect=RuntimeError("Blocked")) as conn:
            client = BreezeX(auto_refresh=False, instrument_dir=tmp, max_retries=0)
            action("set_trading_mode", "PAPER")
            check(call("get_trading_mode", test=lambda x: x == "PAPER"))
            action("renew_session", os.environ["BREEZE_SESSION_TOKEN"])
            check(call("get_session_status", test=lambda x: x["connected"]))
            check(call("is_connected", test=bool))
            for group in (reads, options, stream, paper):
                try:
                    group()
                except Exception as exc:
                    print("FAIL", group.__name__, type(exc).__name__)
                    failed.add(group.__name__)
            check(not write.called and not conn.called)
    missing = methods - passed - failed
    print("Passed", len(methods & (passed - failed)), "of", len(methods))
    print("Failed checks", sorted(failed))
    print("Not run", sorted(missing))
    return int(bool(failed or missing))


if __name__ == "__main__":
    sys.exit(main())
