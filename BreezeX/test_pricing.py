from datetime import date
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from breezex import (BreezeX, InvalidContractError, InvalidInstrumentMasterError,
                     InvalidExpiryError, MarketDataUnavailableError, ValidationError)


def fixture(target, timeout, tick="5"):
    with ZipFile(target, "w") as z:
        z.writestr("NSEScripMaster.txt", """Token,ShortName,ExchangeCode,LotSize,TickSize,Series
NIFTY 50,NIFTY,NIFTY 50,1,0.01,0
12,RELIND,RELIANCE,1,0.01,EQ
13,OTHER,OTHER,1,0.01,EQ
""")
        z.writestr("FONSEScripMaster.txt", f"""Token,ShortName,ExchangeCode,LotSize,TickSize,InstrumentName,ExpiryDate,StrikePrice,OptionType
1,NIFTY,NIFTY,65,{tick},OPTIDX,29-Dec-2026,100,CE
2,NIFTY,NIFTY,65,5,OPTIDX,29-Dec-2026,100,PE
3,NIFTY,NIFTY,65,5,OPTIDX,29-Dec-2026,102.5,CE
4,NIFTY,NIFTY,65,5,OPTIDX,29-Dec-2026,105,CE
5,NIFTY,NIFTY,65,5,OPTIDX,29-Dec-2026,115,PE
6,NIFTY,NIFTY,65,10,FUTIDX,29-Dec-2026,0,XX
7,NIFTY,NIFTY,65,1,OPTIDX,05-Jan-2027,110,CE
8,RELIND,RELIANCE,500,10,FUTSTK,29-Dec-2026,0,XX
""")


class PricingTests(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.download = self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.enterContext(patch("breezex.contracts.today", return_value=date(2026, 12, 27)))
        self.t = BreezeX(api_key="k", api_secret="s", session_token="t", instrument_dir=folder)

    def test_available(self):
        self.assertEqual(self.t.get_available_strikes("NIFTY"), [100, 102.5, 105, 115])
        self.assertEqual(self.t.get_available_strikes("NIFTY", option_type="put"), [100, 115])
        self.assertEqual(self.t.get_available_strikes("NIFTY", 1), [110])
        self.assertEqual(self.t.get_available_strikes("NIFTY", "2027-01-05"), [110])

    def test_intervals(self):
        self.assertEqual(self.t.get_strike_interval("NIFTY"), 2.5)
        self.assertEqual(self.t.get_strike_interval("NIFTY", option_type="PE"), 15)
        with self.assertRaises(MarketDataUnavailableError):
            self.t.get_strike_interval("NIFTY", 1)

    def test_nearest(self):
        self.assertEqual(self.t.get_nearest_strike("NIFTY", 110), 105)
        self.assertEqual(self.t.get_nearest_strike("NIFTY", 112), 115)
        self.assertEqual(self.t.get_nearest_strike("NIFTY", 101.25), 100)
        self.assertEqual(self.t.get_nearest_strike("NIFTY", 500, option_type="CE"), 105)

    def test_tick(self):
        self.assertEqual(self.t.get_tick_size("NIFTY", opt_fut="FUT"), 0.1)
        self.assertEqual(self.t.get_tick_size("NIFTY", expiry=1), 0.01)
        self.assertEqual(self.t.get_tick_size("NIFTY 29 DEC 102.5 CALL"), 0.05)
        self.assertEqual(self.t.get_tick_size(self.t.get_future_script("NIFTY")), 0.1)
        self.assertEqual(self.t.get_tick_size("RELIANCE"), 0.1)
        with self.assertRaises(MarketDataUnavailableError):
            self.t.get_tick_size("OTHER")
        self.assertEqual(self.t.get_tick_size("OTHER", allow_unverified=True), 0.01)

    def test_errors(self):
        with self.assertRaises(InvalidContractError):
            self.t.get_tick_size("NIFTY")
        with self.assertRaises(InvalidContractError):
            self.t.get_available_strikes("NIFTY", option_type="invalid")
        with self.assertRaises(InvalidExpiryError):
            self.t.get_available_strikes("NIFTY", -1)
        with self.assertRaises(MarketDataUnavailableError):
            self.t.get_available_strikes("NIFTY", 1, "PE")

    def test_refresh(self):
        self.assertEqual(self.t.get_tick_size("NIFTY 29 DEC 100 CE"), 0.05)
        self.download.side_effect = lambda target, timeout: fixture(target, timeout, tick="0")
        self.t.refresh_instruments()
        with self.assertRaises(InvalidInstrumentMasterError):
            self.t.get_tick_size("NIFTY 29 DEC 100 CE")
        with self.assertRaises(InvalidContractError):
            self.t.get_tick_size("NIFTY", opt_fut="OPTION")

    def test_rounding(self):
        r = BreezeX.round_to_tick_size
        self.assertEqual(r(101.025, 0.05), 101.05)
        self.assertEqual(r("101.025", "0.05", "down"), 101)
        self.assertEqual(r(101.01, 0.05, "up"), 101.05)
        self.assertEqual(r(2.50, 0.25, "up"), 2.5)
        self.assertEqual(r(7.5, 5), 10)
        self.assertEqual(r(0, 0.05), 0)
        for args in ((1, 0), (-1, 1), (1, "NaN"), (True, 1), (1, 1, "bad")):
            with self.assertRaises(ValidationError):
                r(*args)
