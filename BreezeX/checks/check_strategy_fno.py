"""Offline derivative selection and paper execution using a synthetic strike ladder."""
from contextlib import contextmanager
from zipfile import ZipFile

from breezex import trading_calendar as cal
if __package__:
    from .check_strategy_execution import simulation
    from ._fixtures import fixture
else:
    from check_strategy_execution import simulation
    from _fixtures import fixture


def ladder(target, timeout):
    fixture(target, timeout)
    with ZipFile(target) as archive:
        files = {key: archive.read(key) for key in archive.namelist()}
    files["FONSEScripMaster.txt"] += b"""7,NIFTY,NIFTY 50,65,5,OPTIDX,29-Dec-2026,24950,CE
8,NIFTY,NIFTY 50,65,5,OPTIDX,29-Dec-2026,25050,CE
9,NIFTY,NIFTY 50,65,5,OPTIDX,29-Dec-2026,24950,PE
10,NIFTY,NIFTY 50,65,5,OPTIDX,29-Dec-2026,25050,PE
11,NIFTY,NIFTY 50,50,5,OPTIDX,05-Jan-2027,25000,CE
"""
    with ZipFile(target, "w") as archive:
        for key, data in files.items():
            archive.writestr(key, data)


@contextmanager
def market(*, download=ladder):
    with simulation(download=download) as (bot, client, step):
        bot.clear_auto_execution("trend")
        bot.update_strategy("trend", symbol="NIFTY", exchange="INDEX")
        bot.set_signal_rules("trend", entry=("close", ">", 24990), exit=("close", "<", 24990))
        client.get_live_freshness.return_value = {"NIFTY": {"is_fresh": True}}
        prices = {}
        def cached(symbol, **kwargs):
            if symbol in prices:
                return dict(ltp=prices[symbol], last_trade_time=cal._now())
        client.get_cached_tick.side_effect = cached

        def poll(minute, spot):
            prices["NIFTY"] = spot
            return step(minute, spot)
        yield bot, client, prices, poll


def main():
    with market() as (bot, client, prices, poll):
        bot.set_fno_execution("trend", client, product="CALL", strike="ATM", lots=1)
        symbol = bot.preview_fno_contract("trend", spot_price=25000)["symbol"]
        bot.start()
        prices[symbol] = 105
        entry = poll(0, 25000)["execution"]
        prices[symbol] = 96
        exit_order = poll(1, 24950)["execution"]
        for report in (entry, exit_order):
            print(report["action"], report["contract"]["symbol"], report["quantity"], report["fill_price"])
            if report["status"] != "FILLED" or report["contract"]["symbol"] != symbol:
                raise AssertionError(report)


if __name__ == "__main__":
    main()
