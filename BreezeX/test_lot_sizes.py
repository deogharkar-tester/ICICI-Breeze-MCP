from datetime import date, datetime
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from breezex import (BreezeX, InvalidContractError, InvalidExpiryError,
                     InvalidInstrumentMasterError, InvalidSymbolError)
from breezex.instrument_cache import IST


def fixture(target, timeout, *, lot="65", put="65", extra=""):
    with ZipFile(target, "w") as archive:
        archive.writestr("NSEScripMaster.txt", """Token,ShortName,ExchangeCode,LotSize,TickSize,Series
NIFTY 50,NIFTY,NIFTY 50,1,5,0
123,RELIND,RELIANCE,1,5,EQ
""")
        archive.writestr("FONSEScripMaster.txt", f"""Token,ShortName,ExchangeCode,LotSize,TickSize,InstrumentName,ExpiryDate,StrikePrice,OptionType
1,NIFTY,NIFTY,{lot},5,OPTIDX,29-Dec-2026,25000,CE
2,NIFTY,NIFTY,{put},5,OPTIDX,29-Dec-2026,25000,PE
3,NIFTY,NIFTY,55,5,OPTIDX,05-Jan-2027,25000,CE
4,NIFTY,NIFTY,65,5,FUTIDX,29-Dec-2026,0,XX
5,NIFTY,NIFTY,45,5,FUTIDX,25-Jan-2027,0,XX
6,RELIND,RELIANCE,500,5,OPTSTK,29-Dec-2026,1250.5,PE
{extra}""")


class LotTests(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.download = self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.clock = self.enterContext(patch("breezex.contracts.datetime", wraps=datetime))
        self.clock.now.return_value = datetime(2026, 12, 27, 10, tzinfo=IST)
        self.t = BreezeX(api_key="a", api_secret="b", session_token="c", instrument_dir=folder)

    def test_revisions_and_product_slots(self):
        self.assertEqual(self.t.get_lot_size("NIFTY 50"), 65)
        self.assertEqual(self.t.get_lot_size("NIFTY", expiry=1), 55)
        self.assertEqual(self.t.get_lot_size("NIFTY", expiry=1, opt_fut="FUT"), 45)
        self.assertEqual(self.t.get_lot_size("NIFTY", "2027-01-05"), 55)
        self.assertEqual(self.t.get_lot_size("NIFTY", date(2027, 1, 25), "FUTURE"), 45)

    def test_generated_and_short_symbols(self):
        future = self.t.get_future_script("NIFTY", 1)
        put = self.t.get_option_symbol("RELIANCE", 0, 1250.5, "PE")
        self.assertEqual(self.t.get_lot_size(tradingsymbol=future), 45)
        self.assertEqual(self.t.get_lot_size(put), 500)
        self.assertEqual(self.t.get_lot_size("nifty 29 dec 25000 call"), 65)
        self.assertEqual(self.t.get_lot_size("RELIND"), 500)

    def test_invalid_requests(self):
        with self.assertRaises(InvalidSymbolError):
            self.t.get_lot_size("UNKNOWN")
        with self.assertRaises(InvalidExpiryError):
            self.t.get_lot_size("NIFTY", -1)
        with self.assertRaises(InvalidContractError):
            self.t.get_lot_size("NIFTY 29 DEC FUT", opt_fut="OPTION")
        with self.assertRaises(InvalidContractError):
            self.t.get_lot_size("NIFTY 29 DEC FUT", expiry=1)
        with self.assertRaises(InvalidContractError):
            self.t.get_lot_size("NIFTY 29 DEC 26000 CE")

    def test_rollover(self):
        self.clock.now.return_value = datetime(2026, 12, 29, 15, 30, tzinfo=IST)
        self.assertEqual(self.t.get_lot_size("NIFTY"), 55)
        self.assertEqual(self.t.get_lot_size("NIFTY", opt_fut="FUTURE"), 45)

    def test_refresh_and_ambiguous_sizes(self):
        self.assertEqual(self.t.get_lot_size("NIFTY"), 65)
        self.download.side_effect = lambda f, t: fixture(f, t, put="50")
        self.t.refresh_instruments()
        with self.assertRaises(InvalidContractError):
            self.t.get_lot_size("NIFTY")
        self.assertEqual(self.t.get_lot_size("NIFTY 29 DEC 25000 PE"), 50)

    def test_invalid_or_conflicting_lot(self):
        for params in (dict(lot="0"), dict(lot=""), dict(lot="1.5"),
                       dict(extra="7,NIFTY,NIFTY,10,5,OPTIDX,29-Dec-2026,25000,CE")):
            self.download.side_effect = lambda f, t: fixture(f, t, **params)
            self.t.refresh_instruments()
            with self.assertRaises(InvalidInstrumentMasterError):
                self.t.get_lot_size("NIFTY 29 DEC 25000 CE")
