import hashlib
import json
import unittest
from datetime import date, datetime, UTC
from unittest.mock import patch
import server
from breezex import api as s


class Tests(unittest.TestCase):
    def setUp(self):
        s.session = None
        self.conn = self.enterContext(patch.object(s, "HTTPSConnection")).return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200
        self.enterContext(patch.dict(s.os.environ, dict(BREEZE_API_KEY="key",
            BREEZE_API_SECRET="secret", BREEZE_SESSION_TOKEN="login"), clear=True))

    def test_reads(self):
        self.response.read.side_effect = [b'{"Success":{"session_token":"session"}}'] + [
            b'{"Success":[{"open_interest":42}],"Status":200}'] * 9
        now = datetime.now(UTC)
        s.quote("icibank")
        s.history("ICIBANK", "1day", now, now)
        self.assertEqual(s.option_chain("NIFTY", date.today(), "put")["data"][0]["open_interest"], 42)
        s.portfolio()
        s.positions()
        s.orders("NSE", now, now)
        s.funds()
        s.margins()
        s.holdings()
        calls = [c.args for c in self.conn.request.call_args_list]
        self.assertEqual(len(calls), 10)
        self.assertEqual({c[1].split("?")[0].split("/")[-1] for c in calls}, s.routes | {"customerdetails"})
        self.assertIn("exch_code=NSE", calls[2][1])
        for method, url, body, headers in calls:
            self.assertEqual(method, "GET")
            if "/v1/" in url and "customerdetails" not in url:
                self.assertEqual(headers["X-SessionToken"], "session")
                signed = (headers["X-Timestamp"] + body + "secret").encode()
                self.assertEqual(headers["X-Checksum"], "token " + hashlib.sha256(signed).hexdigest())

    def test_rejections(self):
        with self.assertRaises(ValueError):
            s.quote("NIFTY", "options", date.today(), "call")
        with self.assertRaises(ValueError):
            s.query("place_order")
        s.os.environ.clear()
        with self.assertRaises(ValueError):
            s.funds()
        self.conn.request.assert_not_called()

    def test_error_privacy(self):
        self.response.read.return_value = b'{"Status":401,"Error":"private"}'
        with self.assertRaises(RuntimeError) as err:
            s.funds()
        self.assertNotIn("private", str(err.exception))


if __name__ == "__main__":
    unittest.main()
