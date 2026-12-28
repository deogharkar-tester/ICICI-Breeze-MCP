import io
from datetime import date
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from breezex import (BreezeX, InvalidContractError, InvalidExpiryError,
                     InvalidSymbolError, MarketDataUnavailableError, api)
from tests.test_instrument_master import archive


def fixture():
    data = io.BytesIO()
    with ZipFile(io.BytesIO(archive())) as src, ZipFile(data, "w") as z:
        z.writestr("NSEScripMaster.txt", src.read("NSEScripMaster.txt"))
        z.writestr("FONSEScripMaster.txt", """Token,ShortName,ExchangeCode,LotSize,TickSize,InstrumentName,ExpiryDate,StrikePrice,OptionType
1,NIFTY,NIFTY,10,5,OPTIDX,05-Jan-2027,25000,CE
2,NIFTY,NIFTY,10,5,OPTIDX,12-Jan-2027,25000,PE
3,NIFTY,NIFTY,10,5,FUTIDX,26-Jan-2027,0,XX
4,NIFTY,NIFTY,10,5,FUTIDX,29-Dec-2026,0,XX
5,BANBAN,BANDHANBNK,10,5,OPTSTK,26-Jan-2027,207.5,PE
6,NIFTY,NIFTY,10,5,OPTIDX,05-Jan-2028,25000,CE
""")
    return data.getvalue()


class ContractTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("breezex.instrument_master._download",
                                side_effect=lambda target, timeout: target.write(fixture())))
        self.enterContext(patch("breezex.contracts.today", return_value=date(2027, 1, 1)))
        self.t = BreezeX(api_key="key", api_secret="secret", session_token="token",
                         instrument_dir=root, symbols={"BANDHANBNK": "BANBAN"})

    def test_expiry_lists(self):
        self.assertEqual(self.t.get_future_script("nifty"), "NIFTY 26 JAN 2027 FUT")
        self.assertEqual(self.t.get_option_symbol("NIFTY", 0, 25000.0, "ce"), "NIFTY 05 JAN 2027 25000 CALL")
        self.assertEqual(self.t.get_option_symbol("NIFTY", 1, 25000, "PUT"), "NIFTY 12 JAN 2027 25000 PUT")

    def test_expiry_rejections(self):
        for expiry in (-1, 1, True, "2026-12-29", "2027-01-05", "bad"):
            with self.assertRaises(InvalidExpiryError):
                self.t.get_future_script("NIFTY", expiry)
        with self.assertRaises(InvalidExpiryError):
            self.t.get_quote("NIFTY 05 JAN 25000 CE")
        with self.assertRaises(InvalidSymbolError):
            self.t.get_future_script("UNKNOWN")

    def test_invalid_contract(self):
        for strike, side in [(25001, "CE"), (25000, "PE"), ("NaN", "CE"), (25000, None)]:
            with self.assertRaises(InvalidContractError):
                self.t.get_option_symbol("NIFTY", 0, strike, side)
        with self.assertRaises(InvalidContractError):
            self.t.get_quote("NIFTY 26 JAN FUT", expiry=0)

    def test_fractional_and_yearless(self):
        name = self.t.get_option_symbol("BANDHANBNK", "2027-01-26", "207.50", "PE")
        self.assertEqual(name, "BANDHANBNK 26 JAN 2027 207.5 PUT")
        with patch.object(api, "history", return_value={"data": []}) as call:
            self.t.get_long_term_historical_data(name, "NFO", 5, "2027-01-01", "2027-01-01")
            self.assertEqual(call.call_args.kwargs["strike"], 207.5)
            self.assertEqual(call.call_args.kwargs["symbol"], "BANBAN")
        self.assertEqual(self.t._contract("NIFTY 12 JAN 25000 PE")["side"], "put")

    def test_futures_request(self):
        row = dict(exchange_code="NFO", stock_code="NIFTY", expiry_date="26-Jan-2027",
                   strike_price=0, right="*", ltp=123)
        with patch.object(api, "query", return_value={"data": [row]}) as call:
            name = self.t.get_future_script("NIFTY")
            self.assertEqual(self.t.get_ltp_data(name), {name: 123})
            self.assertEqual(call.call_args.kwargs["right"], "others")

    def test_matching_contract_only(self):
        row = dict(exchange_code="NFO", stock_code="NIFTY", expiry_date="05-Jan-2027",
                   strike_price=25000, right="C", ltp=100)
        name = self.t.get_option_symbol("NIFTY", 0, 25000, "CE")
        with patch.object(api, "quote") as quote:
            quote.return_value = {"data": [dict(row, right="P"), dict(row, strike_price=25100),
                                            dict(row, expiry_date="05-Jan-2028")]}
            with self.assertRaises(MarketDataUnavailableError):
                self.t.get_quote(name)
            quote.return_value["data"].append(row)
            self.assertEqual(self.t.get_quote(name), row)
