import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import pandas as pd

from breezex import BacktestEngine, ValidationError
from .test_backtest_multileg import engine, simulate
from .test_backtest_reports import setup_engine


def points(page):
    return json.loads(page.split("const points=", 1)[1].split(";", 1)[0])


class ChartTests(TestCase):
    def test_dashboard(self):
        bt = setup_engine(brokerage=1)
        result = bt.run_backtest(execute_orders=True, quantity=10)
        page = bt.plot_backtest(result)
        self.assertEqual(page.count("<svg "), 3)
        self.assertEqual(page.count('class="cursor"'), 2)
        self.assertNotIn("https://", page)
        self.assertEqual(len(points(page)), 4)
        self.assertEqual(points(page)[-1][1:], ["100,079.00", "20.00", "0.02"])
        self.assertIn("2026-01-27 · ₹80.00", page)

    def test_drawdown(self):
        bt = setup_engine()
        page = bt.plot_backtest(bt.run_backtest(execute_orders=True, quantity=10))
        self.assertIn("-0.02%", page)
        self.assertEqual(points(page)[2][2], "0.00")

    def test_basket(self):
        bt = engine(brokerage=1)
        page = bt.plot_backtest(simulate(bt))
        self.assertEqual(points(page)[-1][1], "100,046.00")
        self.assertIn("Closed trades<strong>1</strong>", page)

    def test_single_bar(self):
        bt = BacktestEngine()
        bt.prepare_backtest_data(pd.DataFrame([dict(timestamp="2026-01-05 09:15",
                                                     open=10, high=10, low=10, close=10)]))
        bt.set_entry_conditions(("close", ">", 100))
        page = bt.plot_backtest(bt.run_backtest(execute_orders=True))
        self.assertEqual(len(points(page)), 1)
        self.assertNotIn("NaN", page)
        self.assertIn('cx="552.0"', page)

    def test_escaping(self):
        bt = setup_engine()
        bt.register_strategy("<script>unsafe</script>", lambda history: "HOLD")
        page = bt.plot_backtest(bt.run_backtest(execute_orders=True), title="<b>Sample</b>")
        self.assertIn("&lt;b&gt;Sample&lt;/b&gt;", page)
        self.assertNotIn("<script>unsafe", page)

    def test_validation(self):
        bt = setup_engine()
        with self.assertRaises(ValidationError):
            bt.plot_backtest(bt.run_backtest())
        with self.assertRaises(ValidationError):
            bt.plot_backtest(bt.run_backtest(execute_orders=True), title=" ")

    def test_new_file(self):
        bt = setup_engine()
        result = bt.run_backtest(execute_orders=True)
        with TemporaryDirectory() as folder:
            path = bt.export_backtest_chart(result, Path(folder) / "chart.html")
            self.assertEqual(path.read_text(encoding="utf-8"), bt.plot_backtest(result))
            with self.assertRaises(FileExistsError):
                bt.export_backtest_chart(result, path)
