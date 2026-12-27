from datetime import date
import io
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import pandas as pd
from breezex import BreezeX, InvalidExpiryError, InvalidInstrumentMasterError, ValidationError


def fixture(target, timeout, lot=65):
    with ZipFile(target, "w") as z:
        z.writestr("NSEScripMaster.txt", """Token,ShortName,ExchangeCode,LotSize,TickSize,Series,CompanyName
NIFTY 50,NIFTY,NIFTY 50,1,0.01,0,Nifty 50
NIFTY BANK,CNXBAN,NIFTY BANK,1,0.01,0,Nifty Bank
0012,RELIND,RELIANCE,1,0.01,EQ,Reliance Industries
13,NIFTYETF,NIFTYETF,1,0.01,EQ,ETF
""")
        z.writestr("FONSEScripMaster.txt", f"""Token,ShortName,ExchangeCode,LotSize,TickSize,InstrumentName,ExpiryDate,StrikePrice,OptionType
1,NIFTY,NIFTY 50,{lot},5,OPTIDX,29-Dec-2026,25000,CE
2,NIFTY,NIFTY 50,{lot},5,OPTIDX,29-Dec-2026,25000,PE
3,NIFTY,NIFTY 50,{lot},10,FUTIDX,29-Dec-2026,0,XX
4,CNXBAN,NIFTY BANK,30,20,FUTIDX,29-Dec-2026,0,XX
5,RELIND,RELIANCE,500,10,FUTSTK,29-Dec-2026,0,XX
6,RELIND,RELIANCE,500,5,OPTSTK,29-Dec-2026,1200.5,PE
""")


class FrameTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.download = self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.t = BreezeX(instrument_dir=root, api_key="a", api_secret="b", session_token="c")
        self.search = self.t.search_instrument

    def test_columns(self):
        df = self.t.instrument_df
        self.assertEqual(len(df), 10)
        self.assertTrue(pd.api.types.is_datetime64_any_dtype(df.expiry))
        self.assertTrue(pd.api.types.is_numeric_dtype(df.strike_price))
        self.assertEqual(df.SEM_CUSTOM_SYMBOL.tolist(), df.trading_symbol.tolist())
        self.assertTrue(df[df.SEM_EXM_EXCH_ID == "MCX"].empty)
        self.assertEqual(self.search("RELIANCE", "NSE").iloc[0].tick_size, 0.1)
        self.assertTrue(pd.isna(self.search("NIFTYETF").iloc[0].tick_size))

    def test_filters(self):
        result = self.search("nifty", "nfo", expiry=date(2026, 12, 29),
                             option_type="call", strike_price=25000, instrument_type="OPTIDX")
        self.assertEqual(result.trading_symbol.tolist(), ["NIFTY 29 DEC 2026 25000 CALL"])
        self.assertEqual(result.tick_size.tolist(), [0.05])
        self.assertEqual(self.search("BANKNIFTY", "NFO").stock_code.tolist(), ["CNXBAN"])
        self.assertEqual(self.search("RELIND", strike_price=1200.5).option_type.tolist(), ["PE"])
        self.assertEqual(len(self.search("NIFTY", "NFO")), 3)
        self.assertEqual(len(self.search("NIFTY", exact=False)), 7)
        self.assertEqual(len(self.search("industries")), 1)
        self.assertTrue(self.search("industries", exact=True).empty)
        self.assertEqual(len(self.search(limit=2)), 2)

    def test_isolation_and_refresh(self):
        frame = self.t.instrument_df
        frame.loc[:, "lot_size"] = 0
        result = self.search("NIFTY", "NFO")
        self.assertEqual(result.lot_size.tolist(), [65] * 3)
        result.loc[:, "lot_size"] = 0
        self.assertEqual(self.search("NIFTY", "NFO").lot_size.tolist(), [65] * 3)
        self.download.side_effect = lambda target, timeout: fixture(target, timeout, 75)
        self.t.refresh_instruments()
        self.assertEqual(self.search("NIFTY", "NFO").lot_size.tolist(), [75] * 3)

    def test_literal_and_validation(self):
        result = self.search(".*")
        self.assertTrue(result.empty)
        self.assertEqual(list(result), list(self.t.instrument_df))
        for args in (dict(exchange="MCX"), dict(option_type="X"), dict(limit=0)):
            with self.assertRaises(ValidationError):
                self.search(**args)
        with self.assertRaises(InvalidExpiryError):
            self.search(expiry=0)

    def test_csv(self):
        data = self.t.instrument_df.to_csv(index=False)
        frame = pd.read_csv(io.StringIO(data), dtype=str)
        self.assertIn("0012", frame.token.tolist())
        self.assertIn("RELIANCE 29 DEC 2026 1200.5 PUT", frame.trading_symbol.tolist())

    def test_no_cache(self):
        with TemporaryDirectory() as folder:
            other = BreezeX(instrument_dir=folder, auto_refresh=False, api_key="a", api_secret="b", session_token="c")
            with self.assertRaises(InvalidInstrumentMasterError):
                _ = other.instrument_df
