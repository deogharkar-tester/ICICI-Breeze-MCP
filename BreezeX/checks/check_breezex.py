"""Check all public BreezeX client methods. Only renewal uses simulated responses."""
import argparse
import inspect
import sys
import time
from tempfile import TemporaryDirectory
from pathlib import Path
from datetime import date
from unittest.mock import patch

import pandas as pd
from breezex import BreezeX, BreezeXError, api


def check_renewal():
    # Use a disposable client and fake transport. Never touch the user's token.
    sample = BreezeX(auto_refresh=False, api_key="sample", api_secret="sample", session_token="old")
    with patch.object(api, "fetch", side_effect=[{"session_token": "issued"}, [], []]) as mock:
        sample.renew_session("replacement")
        return (sample.is_connected() and mock.call_count == 3
                and mock.call_args_list[0].args[1]["SessionToken"] == "replacement"
                and mock.call_args.args[2]["X-SessionToken"] == "issued")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expiry", type=date.fromisoformat, help="Listed NIFTY expiry YYYY-MM-DD")
    parser.add_argument("--session-date", type=date.fromisoformat, help="Completed regular NSE session")
    parser.add_argument("--skip-accounts", action="store_true", help="Skip five private read-only checks")
    parser.add_argument("--websocket", action="store_true", help="Also check the optional market socket")
    args = parser.parse_args()
    expiry = args.expiry if args.expiry is not None else 0

    methods = {name for name, fn in inspect.getmembers(BreezeX, inspect.isfunction)
               if not name.startswith("_")}
    if not args.websocket:
        methods -= {"get_live_freshness", "ws_connect", "ws_disconnect", "is_ws_connected", "get_ws_status",
                    "ws_subscribe", "ws_unsubscribe", "ws_unsubscribe_all", "get_ws_subscriptions",
                    "get_live_ltp", "set_tick_callback", "wait_for_tick", "get_tick_stats",
                    "set_depth_callback", "wait_for_depth", "get_depth_stats", "get_live_depth", "get_live_candles"}
    results = {}

    def report(name, status, detail=""):
        results[name] = status
        print(f"{status:5} {name:32} {detail}", flush=True)

    def check(name, test, detail="live"):
        try:
            if test():
                report(name, "PASS", detail)
            else:
                report(name, "FAIL", "unexpected result")
        except BreezeXError as exc:
            report(name, "FAIL", exc.status)
        except Exception as exc:
            report(name, "FAIL", type(exc).__name__)

    def summary():
        for name in sorted(methods - results.keys()):
            report(name, "SKIP", "not reached")
        passed, failed, skipped = [list(results.values()).count(x) for x in ("PASS", "FAIL", "SKIP")]
        print(f"\n{passed} passed, {failed} failed, {skipped} skipped")
        return int(bool(failed or skipped > (5 if args.skip_accounts else 0)))

    check("renew_session", check_renewal, "simulated, no token changes")
    try:
        t = BreezeX()
        status = t.get_session_status()
    except BreezeXError as exc:
        report("get_session_status", "FAIL", exc.status)
        return summary()
    report("get_session_status", "PASS" if status["connected"] else "FAIL", status["status"])
    if not status["connected"]:
        return summary()

    if args.websocket:
        try:
            check("ws_connect", lambda: t.ws_connect()["connected"])
            check("is_ws_connected", t.is_ws_connected, "local")
            check("get_ws_status", lambda: t.get_ws_status()["status"] == "connected", "local")
            check("ws_subscribe", lambda: len(t.ws_subscribe(["RELIANCE", "NIFTY"])) == 2, "local joins")
            check("get_ws_subscriptions", lambda: len(t.get_ws_subscriptions()["quote"]) == 2, "local")
            check("get_live_freshness", lambda: set(t.get_live_freshness()) == {"NIFTY", "RELIANCE"}, "local")
            check("set_tick_callback", lambda: t.set_tick_callback(None) is None, "local")
            check("wait_for_tick", lambda: isinstance(t.wait_for_tick(timeout=.5), (dict, type(None))),
                  "bounded wait, timeout allowed")
            check("get_live_ltp", lambda: isinstance(t.get_live_ltp("NIFTY", timeout=.5), (float, type(None))),
                  "bounded wait, timeout allowed")
            check("get_live_candles", lambda: "is_closed" in t.get_live_candles("NIFTY", 5),
                  "local, empty outside session allowed")
            check("get_tick_stats", lambda: t.get_tick_stats()["received"] >= 0, "local")
            check("set_depth_callback", lambda: t.set_depth_callback(None) is None, "local")
            if t.is_ws_connected():
                t.ws_subscribe("RELIANCE", feed="depth")
                check("wait_for_depth", lambda: isinstance(t.wait_for_depth(timeout=.5), (dict, type(None))),
                      "bounded wait, timeout allowed")
                check("get_live_depth", lambda: isinstance(t.get_live_depth("RELIANCE", timeout=.5),
                                                           (pd.DataFrame, type(None))),
                      "bounded wait, timeout allowed")
                check("get_depth_stats", lambda: t.get_depth_stats()["received"] >= 0, "local")
                t.ws_unsubscribe_all(feed="depth")
            check("ws_unsubscribe", lambda: len(t.ws_unsubscribe("RELIANCE")) == 1, "local leave")
            check("ws_unsubscribe_all", lambda: t.ws_unsubscribe_all() == 1, "local cleanup")
        finally:
            check("ws_disconnect", lambda: t.ws_disconnect() is None and not t.is_ws_connected())

    check("get_cached_tick", lambda: t.get_cached_tick("NIFTY") is None, "empty after disconnect")
    check("get_cached_ltp", lambda: t.get_cached_ltp("NIFTY") is None, "empty after disconnect")
    check("get_cached_ltp_data", lambda: t.get_cached_ltp_data("NIFTY") == {"NIFTY": None}, "local")
    check("get_cached_depth", lambda: t.get_cached_depth("RELIANCE") is None, "local")
    check("clear_live_cache", lambda: t.clear_live_cache() == 0, "local")
    check("refresh_instruments", lambda: t.refresh_instruments(force=False)["fresh"], "daily check")
    check("get_instrument_status", lambda: t.get_instrument_status()["available"], "local")

    check("instrument_df", lambda: len(t.instrument_df) == sum(t.get_instrument_status()[k]["rows"] for k in ("nse", "nfo")), "local property")
    check("search_instrument", lambda: not t.search_instrument("NIFTY", "NFO", instrument_type="FUTURE").empty, "local")
    check("get_instrument_token", lambda: t.get_instrument_token("RELIANCE").isdecimal(), "local")
    check("get_ws_token", lambda: t.get_ws_token("NIFTY") == "4.1!NIFTY 50", "local")
    check("get_ws_tokens", lambda: len(t.get_ws_tokens(["NIFTY", t.get_future_script("NIFTY")])) == 2, "local")
    check("get_stock_code", lambda: t.get_stock_code("RELIANCE") == "RELIND", "local")
    check("get_trading_symbol", lambda: t.get_trading_symbol("RELIND") == "RELIANCE", "local")

    def master():
        with TemporaryDirectory() as folder:
            result = t.download_instrument_master(folder)
            return all(result[s]["rows"] > 0 and Path(result[s]["path"]).is_file()
                       for s in ("nse", "nfo"))

    check("download_instrument_master", master, "live, temporary directory")
    check("is_trading_day", lambda: not t.is_trading_day("2026-12-25"), "calendar")
    check("is_market_open", lambda: t.is_market_open("2026-12-24T10:00"), "calendar")
    check("get_holidays", lambda: date(2026, 12, 25) in t.get_holidays(2026), "calendar")
    check("get_previous_trading_day", lambda: t.get_previous_trading_day("2026-12-28") == date(2026, 12, 24), "calendar")
    check("get_next_trading_day", lambda: t.get_next_trading_day("2026-12-24") == date(2026, 12, 28), "calendar")
    check("get_trading_days_between", lambda: len(t.get_trading_days_between("2026-12-24", "2026-12-28")) == 2, "calendar")

    # Each session check also calls the quote endpoint. Space these calls.
    time.sleep(2)
    check("is_connected", t.is_connected)
    time.sleep(2)
    check("get_quote", lambda: t.get_quote("NIFTY")["stock_code"] == "NIFTY")
    time.sleep(2)
    check("get_advanced_quote", lambda: t.get_advanced_quote("NIFTY")["ltp"] > 0)
    time.sleep(2)
    check("get_quotes_df", lambda: len(t.get_quotes_df(["NIFTY", "NIFTY 50"])) == 2)
    time.sleep(2)
    check("get_market_depth", lambda: len(t.get_market_depth("RELIANCE", levels=5)) == 5)
    time.sleep(2)
    check("get_ltp_data", lambda: t.get_ltp_data(["ICICIBANK"])["ICICIBANK"] > 0)

    time.sleep(2)
    check("get_ltp_report", lambda: t.get_ltp_report(["NIFTY", "NIFTY 50"])["NIFTY"]["status"] == "ok")

    session = args.session_date

    def recent():
        nonlocal session
        df = t.get_historical_data("NIFTY", "INDEX", "60")
        if df.empty:
            return False
        if session is None:
            today = pd.Timestamp.now(tz="Asia/Kolkata").date()
            dates = df.timestamp.dt.date
            session = dates[dates < today].max() if (dates < today).any() else None
        return df.timestamp.is_monotonic_increasing and df.close.notna().all()

    def historical():
        for tf, count in (("5", 75), ("60", 7), ("DAY", 1)):
            df = t.get_long_term_historical_data("NIFTY", "INDEX", tf, session, session)
            if (len(df) != count or not df.timestamp.is_unique or not df.timestamp.dt.date.eq(session).all()
                    or not (df.high >= df.low).all()):
                return False
        return True

    check("get_expiry_date", lambda: bool(t.get_expiry_date(Underlying="NIFTY", opt_fut="OPTION")), "local")
    check("get_weekly_expiry", lambda: t.get_weekly_expiry("NIFTY") in t.get_expiry_date("NIFTY"), "local")
    check("get_monthly_expiry", lambda: t.get_monthly_expiry("BANKNIFTY") in t.get_expiry_date("BANKNIFTY", "FUT"), "local")
    check("get_days_to_expiry", lambda: t.get_days_to_expiry("NIFTY", expiry) >= 0, "local")
    atm = None

    def chain():
        nonlocal atm
        atm, df = t.get_option_chain("NIFTY", "INDEX", expiry, 2)
        return (len(df) == 5 and df["Strike Price"].iloc[2] == atm
                and df[["CE LTP", "PE LTP", "CE OI", "PE OI"]].notna().all().all())

    check("get_historical_data", recent)
    if session is None:
        report("get_long_term_historical_data", "SKIP", "supply --session-date YYYY-MM-DD")
    else:
        check("get_long_term_historical_data", historical, f"{session} 5min, 60min, daily")
    time.sleep(2)
    check("get_expired_historical_data", lambda: not t.get_expired_historical_data(
        "NIFTY 22 DEC 2026 25300 CE", "DAY", "2026-12-22", "2026-12-22").empty)
    time.sleep(3)
    check("get_option_chain", chain, f"NIFTY {expiry}")
    time.sleep(3)
    advanced = None

    def advanced_chain():
        nonlocal advanced
        _, advanced = t.get_advanced_option_chain("NIFTY", expiry=expiry, num_strikes=2)
        return advanced.Status.eq("paired").any()

    check("get_advanced_option_chain", advanced_chain)
    check("calculate_pcr", lambda: t.calculate_pcr(advanced)["strike_count"] == len(advanced), "local")
    time.sleep(3)
    check("get_pcr", lambda: t.get_pcr("NIFTY", expiry=expiry)["oi_strikes"] > 0)
    check("calculate_max_pain", lambda: t.calculate_max_pain(advanced, allow_partial=True)["strike_count"] >= 2, "local")
    time.sleep(3)
    check("get_max_pain", lambda: t.get_max_pain("NIFTY", expiry=expiry)["max_pain"] > 0)
    check("calculate_iv", lambda: round(t.calculate_iv(
        100, 95, 10, "CE", "2026-12-29", as_of="2026-09-29T09:30", risk_free_rate=.075), 4) == .313,
        "reference example")
    check("calculate_iv_chain", lambda: "CE IV" in t.calculate_iv_chain(advanced, risk_free_rate=.06),
          "local, illustrative rate")
    time.sleep(3)
    check("get_iv_chain", lambda: "PE IV" in t.get_iv_chain("NIFTY", expiry=expiry, num_strikes=2,
                                                            risk_free_rate=.06))
    check("calculate_greeks", lambda: round(t.calculate_greeks(
        50, 50, "CE", "2026-12-29", risk_free_rate=.1, iv=.3,
        as_of="2026-09-29T09:30")["delta"], 4) == .5955, "reference example")
    check("calculate_greeks_chain", lambda: "PE Gamma" in t.calculate_greeks_chain(
        advanced, risk_free_rate=.06), "local")
    check("select_by_delta", lambda: t.select_by_delta(t.calculate_greeks_chain(
        advanced, risk_free_rate=.06), "CE", .5)["strike"] > 0, "local")
    time.sleep(3)
    check("get_greeks_chain", lambda: "CE Delta" in t.get_greeks_chain(
        "NIFTY", expiry=expiry, num_strikes=2, risk_free_rate=.06))
    for mode in ("ATM", "ITM", "OTM"):
        method = mode + "_Strike_Selection"
        check(method, lambda: len(getattr(t, method)("NIFTY", expiry, spot_price=atm)) ==
              (3 if mode == "ATM" else 4), "listed contracts")
    check("get_available_strikes", lambda: bool(t.get_available_strikes("NIFTY")), "local")
    check("get_strike_interval", lambda: t.get_strike_interval("NIFTY") > 0, "local")
    check("get_nearest_strike", lambda: t.get_nearest_strike("NIFTY", 25000) in t.get_available_strikes("NIFTY"), "local")
    check("get_trading_mode", lambda: t.get_trading_mode() == "PAPER", "local default")
    check("set_trading_mode", lambda: t.set_trading_mode("PAPER") == "PAPER", "local")
    check("subscribe_order_updates", lambda: t.subscribe_order_updates(
        lambda event: None, mode="PAPER")["status"] == "subscribed", "local paper only")
    check("get_order_update_status", lambda: t.get_order_update_status()["mode"] == "PAPER", "local")
    check("unsubscribe_order_updates", lambda: t.unsubscribe_order_updates() is None, "local")
    paper_ids = []

    def paper_placement():
        paper_ids.append(t.place_order("RELIANCE", exchange="NSE", transaction_type="BUY",
                                       quantity=1, order_type="LIMIT", price=1399, paper_price=1400))
        return paper_ids[0].startswith("PAPER-")

    def paper_target():
        key = t.place_target_order("RELIANCE", exchange="NSE", transaction_type="SELL",
                                  quantity=1, target_price=1410, paper_price=1400)
        return t.get_order_status(key) == "OPEN" and t.cancel_order(key) == key

    check("place_target_order", paper_target, "local paper only")

    def paper_stoploss():
        key = t.place_stoploss_order("RELIANCE", exchange="NSE", transaction_type="SELL",
                                    quantity=1, trigger_price=1390, price=1389, paper_price=1400)
        return t.get_order_status(key) == "TRIGGER_PENDING" and t.cancel_order(key) == key

    def paper_trail():
        key = t.place_stoploss_order("RELIANCE", idempotency_key="trail", exchange="NSE", transaction_type="SELL",
                                    quantity=1, trigger_price=1390, price=1389, paper_price=1400)
        try:
            return (t.trailing_stoploss(key, trail_amount=10, paper_price=1405) == key
                    and t.get_paper_order(key)["order"].trigger_price == 1395)
        finally:
            t.cancel_order(key)

    check("trailing_stoploss", paper_trail, "local paper only")
    check("place_stoploss_order", paper_stoploss, "local paper only")
    check("place_order", paper_placement, "local paper only")
    check("modify_order", lambda: paper_ids and t.modify_order(
        paper_ids[0], price=1400, paper_price=1400) == paper_ids[0], "local paper only")
    check("get_paper_order", lambda: paper_ids and t.get_paper_order(paper_ids[0])["status"] == "FILLED",
          "local paper only")
    check("get_execution_price", lambda: t.get_execution_price(paper_ids[0]) == 1400, "local paper only")
    check("get_tradebook", lambda: len(t.get_tradebook(order_id=paper_ids[0])) == 1, "local paper only")
    check("get_order_status", lambda: t.get_order_status(paper_ids[0]) == "FILLED", "local paper only")
    check("get_order_details", lambda: t.get_order_details(paper_ids[0])["filled_quantity"] == 1, "local paper only")
    check("wait_for_order", lambda: t.wait_for_order(paper_ids[0], timeout=0)["is_terminal"], "local paper only")

    def paper_exit():
        key = t.exit_position("RELIANCE", price=1400, paper_price=1400)
        return t.get_order_status(key) == "FILLED"

    def paper_exit_all():
        t.place_order("RELIANCE", exchange="NSE", transaction_type="BUY",
                      quantity=1, order_type="LIMIT", price=1400, paper_price=1400)
        keys = t.exit_all_positions({"RELIANCE": 1401}, paper_prices={"RELIANCE": 1401})
        return t.get_order_status(keys["RELIANCE"]) == "FILLED"

    check("exit_position", paper_exit, "local paper only")
    check("exit_all_positions", paper_exit_all, "local paper only")

    def paper_cancellation():
        key = t.place_order("RELIANCE", idempotency_key="cancel", exchange="NSE", transaction_type="BUY", quantity=1,
                            order_type="LIMIT", price=1399, paper_price=1400)
        return t.cancel_order(key) == key and t.get_paper_order(key)["status"] == "CANCELLED"

    def paper_batch_cancel():
        keys = [t.place_order("RELIANCE", exchange="NSE", transaction_type="BUY", quantity=1,
                              order_type="LIMIT", price=price, paper_price=1400, idempotency_key=f"batch-{price}") for price in (1398, 1399)]
        return t.cancel_all_orders(tradingsymbol="RELIANCE") == keys

    check("cancel_order", paper_cancellation, "local paper only")
    check("cancel_all_orders", paper_batch_cancel, "local paper only")
    check("validate_order", lambda: t.validate_order("RELIANCE", exchange="NSE", transaction_type="BUY",
          quantity=1, order_type="LIMIT", price=1400).product_type == "CASH", "local preview")
    check("get_tick_size", lambda: t.get_tick_size(t.get_future_script("NIFTY")) > 0, "local")
    check("round_to_tick_size", lambda: t.round_to_tick_size(101.025, 0.05) == 101.05, "local")
    check("get_lot_size", lambda: t.get_lot_size(tradingsymbol=t.get_future_script("NIFTY")) > 0, "local")
    check("get_future_script", lambda: t.get_future_script("NIFTY").endswith(" FUT"), "local")
    def option_symbol():
        strike = atm if atm is not None else t.get_available_strikes("NIFTY", expiry, "CE")[0]
        return t.get_option_symbol("NIFTY", expiry, strike, "CE").endswith(" CALL")

    check("get_option_symbol", option_symbol, "local")
    for method in (t.get_positions, t.get_holdings, t.get_orderbook, t.get_funds, t.get_margins):
        if args.skip_accounts:
            report(method.__name__, "SKIP", "account checks disabled")
            continue
        expected = (dict, list) if method in (t.get_funds, t.get_margins) else pd.DataFrame
        check(method.__name__, lambda: isinstance(method(), expected), "live, response type only")
    return summary()


if __name__ == "__main__":
    sys.exit(main())
