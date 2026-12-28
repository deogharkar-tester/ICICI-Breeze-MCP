import io
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from breezex import BreezeX, InvalidSymbolError, api
from tests.test_instrument_master import archive


def fixture(code="RELIND"):
    data = io.BytesIO()
    with ZipFile(io.BytesIO(archive())) as src, ZipFile(data, "w") as z:
        z.writestr("FONSEScripMaster.txt", src.read("FONSEScripMaster.txt"))
        z.writestr("NSEScripMaster.txt", f"""Token,ShortName,ExchangeCode,LotSize,TickSize,Series
1,{code},RELIANCE,1,5,EQ
2,HDFWA2,HDFCBANK,1,5,W3
3,HDFBAN,HDFCBANK,1,5,EQ
4,WELENT,WELENTRP,1,5,EQ
5,WELEN,WELENT,1,5,EQ
6,BOND1,BOND,1,5,N1
7,BOND2,BOND,1,5,N2
8,NIF100,SEM,1,5,0
""")
    return data.getvalue()


class SymbolTests(TestCase):
    def setUp(self):
        self.root = self.enterContext(TemporaryDirectory())
        self.download = self.enterContext(patch("breezex.instrument_master._download"))
        self.download.side_effect = lambda target, timeout: target.write(fixture())
        self.t = self.client()

    def client(self, **kwargs):
        return BreezeX(instrument_dir=self.root, api_key="k", api_secret="s",
                       session_token="t", **kwargs)

    def test_equity_and_series(self):
        self.assertEqual(self.t.get_stock_code(" hdfcbank "), "HDFBAN")
        self.assertEqual(self.t.get_stock_code("HDFCBANK", series="w3"), "HDFWA2")
        self.assertEqual(self.t.get_trading_symbol(" hdfwa2 "), "HDFCBANK")
        self.assertEqual(self.t.get_stock_code("BOND", series="N2"), "BOND2")
        for name in ("BOND", "SEM", "UNKNOWN", "", None):
            with self.assertRaises(InvalidSymbolError):
                self.t.get_stock_code(name)
        with self.assertRaises(InvalidSymbolError):
            self.t.get_trading_symbol("UNKNOWN")

    def test_namespace_collision(self):
        self.assertEqual(self.t.get_stock_code("WELENT"), "WELEN")
        self.assertEqual(self.t.get_stock_code("BREEZE:WELENT"), "WELENT")
        self.assertEqual(self.t.get_trading_symbol("WELENT"), "WELENTRP")
        self.assertEqual(self.t.get_stock_code("RELIND"), "RELIND")

    def test_user_alias_priority(self):
        client = self.client(symbols={" reliance ": "manual"})
        self.assertEqual(client.get_stock_code("RELIANCE"), "MANUAL")
        self.assertEqual(client.get_stock_code("NSE:RELIANCE"), "RELIND")

    def test_new_snapshot(self):
        self.assertEqual(self.t.get_stock_code("RELIANCE"), "RELIND")
        self.download.side_effect = lambda target, timeout: target.write(fixture("NEW"))
        self.client().refresh_instruments()
        self.assertEqual(self.t.get_stock_code("RELIANCE"), "NEW")

    def test_quote_and_history(self):
        with patch.object(api, "quote", return_value={"data": [
                dict(stock_code="RELIND", exchange_code="NSE", ltp="10")]}) as quote:
            self.assertEqual(self.t.get_ltp_data(["reliance"]), {"reliance": 10.0})
            self.assertEqual(quote.call_args.kwargs["symbol"], "RELIND")
        with patch.object(api, "history", return_value={"data": []}) as history:
            self.t.get_long_term_historical_data("RELIANCE", "NSE", "5", "2026-12-24", "2026-12-24")
            self.assertEqual(history.call_args.kwargs["symbol"], "RELIND")
