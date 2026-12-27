import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from breezex import (BreezeX, InstrumentDownloadError, InstrumentMasterError,
                     InvalidInstrumentMasterError, download_instrument_master)
from breezex import instrument_master as master


def archive(nfo=True, malformed=False):
    data = io.BytesIO()
    with ZipFile(data, "w") as z:
        z.writestr("../outside", "ignore")
        z.writestr("NSEScripMaster.txt", '"Token", "ShortName", "ExchangeCode", "Lotsize", "ticksize", "Series"\nCNX 100,NIFTY,NIFTY,1,0.05,EQ\n')
        if nfo:
            z.writestr("FONSEScripMaster.txt",
                       "Token,ShortName,ExchangeCode,LotSize,TickSize,InstrumentName,ExpiryDate,StrikePrice,OptionType\n"
                       + ("1,broken\n" if malformed else "1,NIFTY,NIFTY,10,5,OPTIDX,29-Dec-2026,25000,CE\n"))
    return data.getvalue()


class MasterTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.conn = self.enterContext(patch.object(master, "HTTPSConnection")).return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200

    def supply(self, data):
        self.response.length = len(data)
        self.response.read.side_effect = [data, b""]

    def test_public_download(self):
        self.supply(archive())
        info = download_instrument_master(self.root)
        self.conn.request.assert_called_once_with("GET", master.RESOURCE)
        self.assertEqual(info, json.loads((self.root / "metadata.json").read_text()))
        self.assertEqual(info["nfo"]["rows"], 1)
        self.assertIn("CNX 100", Path(info["nse"]["path"]).read_text())
        self.assertFalse((self.root / "outside").exists())

    def test_preserve_previous(self):
        self.supply(archive())
        client = BreezeX(auto_refresh=False, api_key="key", api_secret="secret", session_token="token")
        original = client.download_instrument_master(self.root)
        for bad in (b"bad zip", archive(False), archive(malformed=True)):
            self.supply(bad)
            with self.assertRaises(InvalidInstrumentMasterError):
                client.download_instrument_master(self.root)
            self.assertEqual(original, json.loads((self.root / "metadata.json").read_text()))
            self.assertTrue(Path(original["nfo"]["path"]).exists())
            self.assertEqual(len(list(self.root.glob("snapshot-*"))), 1)

    def test_limits(self):
        self.response.length = master.MAX_DOWNLOAD + 1
        with self.assertRaises(InvalidInstrumentMasterError):
            download_instrument_master(self.root)
        self.response.status = 404
        with self.assertRaises(InstrumentDownloadError):
            download_instrument_master(self.root)
        self.assertEqual(self.conn.request.call_count, 2)
        self.assertFalse(list(self.root.iterdir()))

    def test_retry(self):
        self.supply(archive())
        self.conn.getresponse.side_effect = [TimeoutError(), self.response]
        with patch.object(master.time, "sleep") as wait:
            download_instrument_master(self.root)
            wait.assert_called_once_with(0.5)

    def test_failed_publish(self):
        self.supply(archive())
        with patch.object(master.os, "replace", side_effect=PermissionError()):
            with self.assertRaises(InstrumentMasterError):
                download_instrument_master(self.root)
        self.assertFalse(list(self.root.iterdir()))
