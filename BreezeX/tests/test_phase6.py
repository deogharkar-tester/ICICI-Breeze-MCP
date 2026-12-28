from contextlib import redirect_stdout
from io import StringIO
from unittest import TestCase
from unittest.mock import patch

from breezex import BreezeX, ValidationError, api
from checks.check_phase6 import main


class Phase6Tests(TestCase):
    def test_integrated_lifecycle(self):
        with redirect_stdout(StringIO()):
            main()

    def test_trade_route_is_client_only(self):
        with patch.object(api, "fetch") as fetch:
            with self.assertRaises(ValidationError):
                api.query("trades")
            fetch.assert_not_called()
            client = BreezeX(api_key="local", api_secret="local", session_token="local", auto_refresh=False)
            fetch.side_effect = [{"session_token":"issued"}, []]
            self.assertTrue(client.get_tradebook(mode="LIVE").empty)
            self.assertEqual(fetch.call_args.args[0], "trades")
            with self.assertRaises(ValidationError):
                client._call(api.query, "squareoff")
            self.assertEqual(fetch.call_count, 2)
