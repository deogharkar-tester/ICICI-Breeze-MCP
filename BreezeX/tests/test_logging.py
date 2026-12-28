import io
import logging
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from breezex import (BreezeX, ConfigurationError, SessionExpiredError, api,
                     configure_logging, disable_logging, logger, requests)


class LoggingTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.file = self.folder / "breezex.log"
        self.addCleanup(disable_logging)
        self.client = BreezeX(auto_refresh=False, api_key="PRIVATE_KEY", api_secret="PRIVATE_SECRET",
                              session_token="PRIVATE_LOGIN")
        self.fetch = self.enterContext(patch.object(api, "fetch"))
        self.enterContext(patch.object(requests.time, "sleep"))
        self.enterContext(patch.object(requests, "budget", requests.RequestBudget()))

    def test_privacy_and_retry(self):
        console = io.StringIO()
        with patch("sys.stderr", console):
            configure_logging(log_dir=self.folder, level="DEBUG", console=True)
            self.fetch.side_effect = [
                {"session_token": "PRIVATE_ISSUED"}, TimeoutError("PRIVATE_TIMEOUT"),
                {"account": "PRIVATE_ACCOUNT"}, SessionExpiredError("PRIVATE_BROKER")]
            self.client.get_funds()
            with self.assertRaises(SessionExpiredError):
                self.client.get_quote("PRIVATE_SYMBOL")
        text = self.file.read_text()
        self.assertEqual(text, console.getvalue())
        self.assertNotIn("PRIVATE", text)
        for event in ("DEBUG request", "WARNING retry", "INFO success",
                      "endpoint=funds attempts=2", "ERROR failure", "status=expired"):
            self.assertIn(event, text)
        if os.name == "posix":
            self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)

    def test_off_reconfigure_and_levels(self):
        root = list(logging.root.handlers)
        self.fetch.side_effect = [{"session_token": "x"}, {}, {}, {}, {}, {}]
        self.client.get_funds()
        self.assertFalse(self.file.exists())
        for _ in range(2):
            configure_logging(log_dir=self.folder)
        self.client.get_funds()
        self.assertEqual(len(self.file.read_text().splitlines()), 1)
        configure_logging(log_dir=self.folder, level="ERROR")
        self.client.get_funds()
        disable_logging()
        self.client.get_funds()
        self.assertEqual(len(self.file.read_text().splitlines()), 1)
        self.assertEqual(root, logging.root.handlers)

    def test_rotation_and_retention(self):
        configure_logging(log_dir=self.folder, backup_count=1)
        old = self.folder / "breezex.log.2000-01-01"
        old.write_text("old")
        self.fetch.side_effect = [{"session_token": "x"}, {}, {}]
        self.client.get_funds()
        logger._log.handlers[0].rolloverAt = int(time.time()) - 1
        self.client.get_funds()
        self.assertFalse(old.exists())
        backups = list(self.folder.glob("breezex.log.*"))
        self.assertEqual(len(backups), 1)
        self.assertIn("customerdetails", backups[0].read_text())
        self.assertNotIn("customerdetails", self.file.read_text())

    def test_configuration(self):
        for settings in ({"level": "verbose"}, {"backup_count": 0}):
            with self.assertRaises(ConfigurationError):
                configure_logging(log_dir=self.folder, **settings)
