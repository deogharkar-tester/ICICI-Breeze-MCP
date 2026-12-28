import io
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from breezex import BreezeX, InvalidSymbolError, api
from tests.test_instrument_master import archive


def fixture(bank="CNXBAN"):
    data = io.BytesIO()
    with ZipFile(io.BytesIO(archive())) as src, ZipFile(data, "w") as z:
        z.writestr("FONSEScripMaster.txt", src.read("FONSEScripMaster.txt"))
        z.writestr("NSEScripMaster.txt", f"""Token,ShortName,ExchangeCode,LotSize,TickSize,Series
NIFTY 50,NIFTY,NIFTY 50,1,5,0
NIFTY BANK,{bank},NIFTY BANK,1,5,0
NIFTY FIN SERVICE,NIFFIN,NIFTY FINANCIAL,1,5,0
NIFTY MID SELECT,NIFSEL,NIFTY MIDCAP,1,5,0
NIFTY NEXT 50,NIFNEX,NIFTY NEXT 50,1,5,0
INDIA VIX,INDVIX,INDVIX,1,5,0
NIFTY AUTO,NIFATO,SEM,1,5,0
NIFTY FMCG,NIFMCG,SEM,1,5,0
123,AUTOEQ,NIFTYAUTO,1,5,EQ
""")
    return data.getvalue()


class IndexMappingTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.download = self.enterContext(patch("breezex.instrument_master._download"))
        self.download.side_effect = lambda target, timeout: target.write(fixture())
        self.t = BreezeX(api_key="a", api_secret="b", session_token="c", instrument_dir=root)

    def test_aliases(self):
        for alias, code in [("nifty50", "NIFTY"), (" BANK nifty ", "CNXBAN"),
                            ("FINNIFTY", "NIFFIN"), ("midcpnifty", "NIFSEL"),
                            ("NIFTYNXT50", "NIFNEX"), ("INDIAVIX", "INDVIX")]:
            self.assertEqual(self.t.get_stock_code(alias), code)
            self.assertEqual(self.t.get_stock_code(self.t.get_trading_symbol(code)), code)

    def test_index_namespace(self):
        self.assertEqual(self.t.get_stock_code("NIFTYAUTO"), "AUTOEQ")
        self.assertEqual(self.t.get_stock_code("INDEX:NIFTYAUTO"), "NIFATO")
        self.assertEqual(self.t.get_trading_symbol("NIFMCG"), "NIFTY FMCG")
        for name in ("SEM", "INDEX:SEM", "INDEX:UNKNOWN"):
            with self.assertRaises(InvalidSymbolError):
                self.t.get_stock_code(name)

    def test_refresh_and_custom_alias(self):
        self.assertEqual(self.t.get_stock_code("BANKNIFTY"), "CNXBAN")
        self.download.side_effect = lambda target, timeout: target.write(fixture("UPDATED"))
        self.t.refresh_instruments()
        self.assertEqual(self.t.get_stock_code("BANKNIFTY"), "UPDATED")
        self.t.symbols["BANKNIFTY"] = "CUSTOM"
        self.assertEqual(self.t.get_stock_code("BANKNIFTY"), "CUSTOM")
        self.assertEqual(self.t.get_stock_code("INDEX:BANKNIFTY"), "UPDATED")

    def test_api_arguments(self):
        with patch.object(api, "quote", return_value={"data": [
                dict(stock_code="CNXBAN", exchange_code="NSE", ltp="10")]}) as quote:
            self.assertEqual(self.t.get_ltp_data("BANKNIFTY"), {"BANKNIFTY": 10.0})
            self.assertEqual(quote.call_args.kwargs["symbol"], "CNXBAN")
        with patch.object(api, "history", return_value={"data": []}) as history:
            self.t.get_long_term_historical_data("FINNIFTY", "INDEX", "DAY", "2026-12-24", "2026-12-24")
            self.assertEqual(history.call_args.kwargs["symbol"], "NIFFIN")
        with (patch.object(api, "option_chain", return_value={"data": [{"strike_price": 100}]}) as chain,
              patch.object(self.t, "get_ltp_data", return_value={"MIDCPNIFTY": 100})):
            self.t.get_option_chain("MIDCPNIFTY", "INDEX", "2026-12-29")
            self.assertEqual(chain.call_args.args[0], "NIFSEL")
