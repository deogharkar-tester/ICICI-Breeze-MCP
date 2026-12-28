import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from breezex import BreezeX, AuthenticationError, ConfigurationError, api, config, renew

LOGIN = b'{"Success":{"session_token":"issued"}}'
OK = b'{"Success":[{"stock_code":"NIFTY","exchange_code":"NSE","ltp":1}]}'
EXPIRED = b'{"Status":500,"Error":"Session token expired: PRIVATE"}'


class AuthTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(config, "path", Path(folder) / "credentials.json"))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        config.save(("app", "secret", "login"))
        self.conn = self.enterContext(patch.object(api, "HTTPSConnection")).return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200
        self.client = BreezeX(auto_refresh=False)

    def test_cache(self):
        self.response.read.side_effect = [LOGIN, OK, OK]
        self.assertTrue(self.client.is_connected())
        self.assertEqual(self.client.get_ltp_data("NIFTY"), {"NIFTY": 1})
        self.assertEqual(self.conn.request.call_count, 3)
        self.assertFalse(set(config.names).intersection(os.environ))

    def test_expiry_and_relogin(self):
        self.response.read.side_effect = [LOGIN, EXPIRED, LOGIN, OK]
        self.assertEqual(self.client.get_session_status(), {"connected": False, "status": "expired"})
        self.assertTrue(self.client.is_connected())

    def test_isolation(self):
        os.environ.update(zip(config.names, ("env", "s", "t")))
        other = BreezeX(auto_refresh=False)
        manual = BreezeX(auto_refresh=False, api_key="manual", api_secret="s", session_token="t")
        self.response.read.side_effect = [LOGIN, OK] * 3
        for client in (other, manual, self.client):
            self.assertTrue(client.is_connected())
        calls = self.conn.request.call_args_list
        self.assertEqual([c.args[3]["X-AppKey"] for c in calls[1::2]], ["env", "manual", "app"])

    def test_bad_config(self):
        with self.assertRaises(ConfigurationError):
            BreezeX(auto_refresh=False, api_key="only")
        config.path.chmod(0o644)
        with self.assertRaises(ConfigurationError):
            BreezeX(auto_refresh=False)
        config.path.chmod(0o600)
        config.path.write_text("PRIVATE")
        with self.assertRaises(ConfigurationError):
            BreezeX(auto_refresh=False)
        self.conn.request.assert_not_called()

    def test_errors(self):
        self.client = BreezeX(auto_refresh=False, max_retries=0)
        self.response.read.side_effect = [TimeoutError("PRIVATE"), b'{"Status":429}', b'{"Status":401,"Error":"PRIVATE"}']
        for status in ("network_error", "rate_limited"):
            self.assertEqual(self.client.get_session_status()["status"], status)
        with self.assertRaises(AuthenticationError) as err:
            self.client.get_quote("NIFTY")
        self.assertNotIn("PRIVATE", str(err.exception))

    def test_memory_renewal(self):
        self.response.read.side_effect = [LOGIN, OK, LOGIN, EXPIRED, OK, LOGIN, OK, OK]
        self.assertTrue(self.client.is_connected())
        with self.assertRaises(AuthenticationError):
            self.client.renew_session("bad")
        self.assertTrue(self.client.is_connected())
        self.client.renew_session("next")
        self.assertTrue(self.client.is_connected())
        self.assertEqual(config.read_file()[2], "login")

    @patch("builtins.print")
    @patch("getpass.getpass", return_value="fresh")
    def test_cli(self, prompt, output):
        self.response.read.side_effect = [EXPIRED, LOGIN, OK]
        self.assertEqual(renew.main(), 1)
        self.assertEqual(config.read_file()[2], "login")
        self.assertEqual(renew.main(), 0)
        self.assertEqual(config.read_file(), ("app", "secret", "fresh"))
        self.assertEqual(config.path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("fresh", str(output.call_args_list))
