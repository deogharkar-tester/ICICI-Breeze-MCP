from datetime import date, datetime
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from breezex import BreezeX, InvalidExpiryError, InvalidContractError, api
from breezex.instrument_cache import IST


def fixture(target, timeout):
    with ZipFile(target, "w") as archive:
        archive.writestr("NSEScripMaster.txt", """Token,ShortName,ExchangeCode,LotSize,TickSize,Series
NIFTY 50,NIFTY,NIFTY 50,1,5,0
NIFTY BANK,CNXBAN,NIFTY BANK,1,5,0
123,RELIND,RELIANCE,1,5,EQ
""")
        rows = ["Token,ShortName,ExchangeCode,LotSize,TickSize,InstrumentName,ExpiryDate,StrikePrice,OptionType"]
        for code in ("NIFTY", "CNXBAN", "RELIND"):
            segment = "STK" if code == "RELIND" else "IDX"
            for day in ("25-Jan-2027", "29-Dec-2026"):
                rows.append(f"1,{code},{code},1,5,FUT{segment},{day},0,XX")
                for side in ("CE", "PE"):
                    rows.append(f"2,{code},{code},1,5,OPT{segment},{day},25000,{side}")
        for day in ("05-Jan-2027", "30-Mar-2027"):
            rows.append(f"3,NIFTY,NIFTY,1,5,OPTIDX,{day},25000,CE")
        archive.writestr("FONSEScripMaster.txt", "\n".join(rows))


class ExpiryTests(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download", side_effect=fixture))
        self.clock = self.enterContext(patch("breezex.contracts.datetime", wraps=datetime))
        self.clock.now.return_value = datetime(2026, 12, 27, 9, tzinfo=IST)
        self.t = BreezeX(api_key="a", api_secret="b", session_token="c", instrument_dir=folder)

    def test_master(self):
        self.assertEqual(self.t.get_expiry_date(Underlying="NIFTY", opt_fut="OPTION"),
                         ["2026-12-29", "2027-01-05", "2027-01-25", "2027-03-30"])
        self.assertEqual(self.t.get_expiry_date("NIFTY", "FUTURE"), ["2026-12-29", "2027-01-25"])
        self.assertEqual(self.t.get_days_to_expiry("NIFTY"), 2)
        self.assertEqual(self.t.get_days_to_expiry("NIFTY", 1), 9)
        self.assertEqual(self.t.get_days_to_expiry("NIFTY", 1, "FUT"), 29)

    def test_cycles(self):
        self.assertEqual(self.t.get_weekly_expiry("NIFTY 50"), "2027-01-05")
        self.assertEqual(self.t.get_monthly_expiry("BANKNIFTY", 1), "2027-01-25")
        self.assertEqual(self.t.get_monthly_expiry("RELIANCE"), "2026-12-29")
        with self.assertRaises(InvalidExpiryError):
            self.t.get_weekly_expiry("BANKNIFTY")
        with self.assertRaises(InvalidExpiryError):
            self.t.get_weekly_expiry("NIFTY", 1)
        with self.assertRaises(InvalidContractError):
            self.t.get_expiry_date("NIFTY", "cash")

    def test_close_rollover(self):
        for minute, index, stock in [(29, 0, 0), (30, 7, 0), (45, 7, 27)]:
            self.clock.now.return_value = datetime(2026, 12, 29, 15, minute, tzinfo=IST)
            self.assertEqual(self.t.get_days_to_expiry("NIFTY"), index)
            self.assertEqual(self.t.get_days_to_expiry("RELIANCE"), stock)
        self.assertEqual(self.t.get_future_script("NIFTY"), "NIFTY 25 JAN 2027 FUT")
        self.assertEqual(self.t.get_days_to_expiry("NIFTY", "2026-12-29"), 0)

    def test_chain_uses_option_dates(self):
        with patch.object(api, "option_chain", return_value={"data": [{"strike_price": 25000}]}) as chain,              patch.object(self.t, "get_ltp_data", return_value={"NIFTY": 25000}):
            self.t.get_option_chain("NIFTY", "INDEX", 1)
            self.assertEqual(chain.call_args.args[1], date(2027, 1, 5))
            self.t.get_option_chain("NIFTY", "INDEX")
            self.assertEqual(chain.call_args.args[1], date(2026, 12, 29))

    def test_history_and_overrides(self):
        with patch.object(api, "history", return_value={"data": []}) as h:
            for fields, day in [({}, 25), (dict(side="CE", strike=25000), 5)]:
                self.t.get_long_term_historical_data("NIFTY", "NFO", 5, "2026-12-24",
                                                     "2026-12-24", expiry=1, **fields)
                self.assertEqual(h.call_args.kwargs["expiry"], date(2027, 1, day))
        self.t.expiries = {"NIFTY": ["2027-01-25"]}
        self.assertEqual(self.t._contract("NIFTY", 0)["expiry"], date(2027, 1, 25))
        with self.assertRaises(InvalidExpiryError):
            self.t._contract("NIFTY", 1)
