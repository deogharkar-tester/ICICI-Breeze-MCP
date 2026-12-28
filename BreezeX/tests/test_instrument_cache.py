from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, InstrumentDownloadError
from breezex import instrument_cache as cache
from tests.test_instrument_master import archive


class CacheTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.download = self.enterContext(patch("breezex.instrument_master._download"))
        self.fixture = archive()
        self.download.side_effect = lambda target, timeout: target.write(self.fixture)

    def client(self, auto=True):
        return BreezeX(api_key="sample", api_secret="sample", session_token="sample",
                       instrument_dir=self.root, auto_refresh=auto, max_retries=0)

    def test_cycle(self):
        data = {"downloaded_utc": "2026-12-25T02:30:00+00:00"}
        for when, expected in [("2026-12-25T08:00", True), ("2026-12-27T10:00", True),
                               ("2026-12-28T07:59", True), ("2026-12-28T08:00", False)]:
            self.assertEqual(cache._current(data, datetime.fromisoformat(when).replace(tzinfo=cache.IST)), expected)

    def test_concurrent_start_and_force(self):
        with ThreadPoolExecutor(4) as pool:
            clients = list(pool.map(lambda _: self.client(), range(4)))
        self.download.assert_called_once()
        self.assertEqual(clients[0].refresh_instruments(force=False)["status"], "cached")
        fresh = clients[1].refresh_instruments()
        self.assertEqual(fresh["status"], "refreshed")
        self.assertEqual(self.download.call_count, 2)
        self.assertEqual(clients[0].get_instrument_status()["nfo"], fresh["nfo"])

    def test_stale_outage_and_recovery(self):
        t = self.client()
        path = self.root / "metadata.json"
        data = json.loads(path.read_text())
        data["downloaded_utc"] = "2020-01-01T00:00:00+00:00"
        path.write_text(json.dumps(data))
        self.assertEqual(t.get_instrument_status()["status"], "stale")
        self.download.side_effect = InstrumentDownloadError("offline")
        t = self.client()
        self.assertEqual(t.get_instrument_status()["status"], "fallback")
        self.assertFalse(t.get_instrument_status()["fresh"])
        self.assertEqual(t.refresh_instruments()["error"], "instrument_download_failed")
        self.download.side_effect = lambda target, timeout: target.write(self.fixture)
        self.assertTrue(self.client().get_instrument_status()["fresh"])
        self.assertIsNone(t.get_instrument_status()["error"])

    def test_corrupt_current_falls_back(self):
        t = self.client()
        old = t.get_instrument_status()
        latest = t.refresh_instruments()
        Path(latest["nse"]["path"]).write_text("tampered")
        self.download.side_effect = InstrumentDownloadError("offline")
        result = t.refresh_instruments(force=False)
        self.assertEqual(result["status"], "fallback")
        self.assertEqual(result["nse"], old["nse"])

    def test_disabled_and_cold_failure(self):
        self.assertFalse(self.client(False).get_instrument_status()["available"])
        self.download.assert_not_called()
        self.download.side_effect = InstrumentDownloadError("offline")
        t = self.client()
        self.assertEqual(t.get_instrument_status()["status"], "unavailable")
        with self.assertRaises(InstrumentDownloadError):
            t.refresh_instruments()

    def test_corruption_triggers_repair(self):
        t = self.client()
        Path(t.get_instrument_status()["nfo"]["path"]).unlink()
        self.assertTrue(self.client().get_instrument_status()["available"])
        self.assertEqual(self.download.call_count, 2)
