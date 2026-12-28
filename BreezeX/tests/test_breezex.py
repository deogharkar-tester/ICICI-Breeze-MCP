import unittest
from unittest.mock import patch
from datetime import datetime, UTC
from breezex import BreezeX, api


class ClientTests(unittest.TestCase):
    def setUp(self):
        with patch("breezex.config.resolve", return_value=("k", "s", "t")):
            self.t = BreezeX(auto_refresh=False, expiries={"NIFTY": ["2026-12-29"]})

    @patch.object(api, "quote")
    def test_alias(self, quote):
        quote.return_value = {"data": [dict(exchange_code="NA"),
            dict(stock_code="ICIBAN", exchange_code="NSE", ltp="55")]}
        self.assertEqual(self.t.get_ltp_data(["ICICIBANK"] * 2), {"ICICIBANK": 55})
        self.assertEqual(quote.call_count, 1)
        self.assertEqual(quote.call_args.kwargs["symbol"], "ICIBAN")

    @patch.object(api, "query")
    def test_history_clock(self, query):
        t = datetime(2026, 12, 24, 3, 45, tzinfo=UTC)
        api.history("NIFTY", "5minute", t, t)
        self.assertEqual(query.call_args.kwargs["from_date"], "2026-12-24T09:15:00.000Z")

    @patch.object(api, "history")
    def test_hourly(self, history):
        history.return_value = {"data": [dict(datetime="2026-12-24 "+time,
            open=1, high=3, low=0, close=i, volume=2)
            for i, time in enumerate(["09:15", "09:45", "10:15"])]}
        df = self.t.get_long_term_historical_data("NIFTY", "INDEX", "60", "2026-12-24", "2026-12-24")
        self.assertEqual(df.volume.tolist(), [4, 2])
        self.assertEqual(df.close.tolist(), [1, 2])

    @patch.object(api, "option_chain")
    def test_chain(self, chain):
        chain.side_effect = [{"data": [dict(strike_price=k, ltp=k+i) for k in strikes]}
                             for i, strikes in enumerate(([100, 110], [110, 100]))]
        with patch.object(self.t, "get_ltp_data", return_value={"NIFTY": 109}):
            atm, df = self.t.get_option_chain("NIFTY", "INDEX", 0, 0)
        self.assertEqual(atm, 110)
        self.assertEqual(df["PE LTP"].tolist(), [111])
        with self.assertRaises(ValueError):
            self.t.get_option_chain("NIFTY", "INDEX", 1)


class PortfolioTests(unittest.TestCase):
    def test_account_reads_share_client_session(self):
        client = BreezeX(auto_refresh=False, api_key="app", api_secret="secret", session_token="login")
        with patch.object(api, "fetch") as fetch:
            fetch.side_effect = [
                {"session_token": "issued"}, [{"qty": 1}], [{"qty": 2}],
                {"balance": 3}, {"margin": 4}, [{"order": 5}],
            ]
            self.assertEqual(client.get_positions().qty.tolist(), [1])
            self.assertEqual(client.get_holdings().qty.tolist(), [2])
            self.assertEqual(client.get_funds(), {"balance": 3})
            self.assertEqual(client.get_margins(), {"margin": 4})
            self.assertEqual(client.get_orderbook().order.tolist(), [5])
            self.assertEqual(fetch.call_count, 6)
            for call in fetch.call_args_list[1:]:
                self.assertEqual(call.args[2]["X-SessionToken"], "issued")
