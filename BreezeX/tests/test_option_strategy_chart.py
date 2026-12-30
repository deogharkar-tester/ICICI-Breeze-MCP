import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breezex import ValidationError
from checks.check_option_strategy_capital import market, spread


def payload(page):
    return json.loads(page.split('type="application/json">')[1].split("</script>")[0])


class PayoffChartTests(TestCase):
    def setUp(self):
        _, self.client, _, _ = self.enterContext(market())
        self.plan = spread().pin_contracts(self.client, spot_price=25000)
        self.path = Path(self.enterContext(TemporaryDirectory())) / "payoff.html"

    def prices(self, plan, *prices):
        rows = plan.resolve_legs(self.client)
        return dict(zip((row["symbol"] for row in rows.values()), prices, strict=True))

    def chart(self, plan, *prices, **kwargs):
        return plan.plot_payoff(self.client, premiums=self.prices(plan, *prices), **kwargs)

    def test_bounded_and_costs(self):
        page = self.chart(self.plan, 100, 70, total_costs=65)
        self.assertIn("₹1,235.00", page)
        self.assertIn("₹2,015.00", page)
        data = payload(page)
        self.assertEqual(data["roots"], [25031])
        self.assertEqual(data["costs"], 65)
        self.assertEqual([l["units"] for l in data["legs"]], [65, -65])
        self.assertNotIn("https://", page)
        self.assertNotIn("<script src", page)

    def test_unlimited_tails(self):
        for leg, slope in (("lower", -65), ("upper", 65)):
            page = self.chart(self.plan.remove_leg(leg), 70)
            self.assertIn("Unlimited", page)
            self.assertEqual(payload(page)["tail"], slope)

    def test_straddle_and_multiple_breakevens(self):
        plan = self.plan.remove_leg("upper").add_leg("put", instrument="PE", direction="LONG", strike=25000)
        page = self.chart(plan, 80, 95)
        self.assertEqual(payload(page)["roots"], [24825, 25175])
        self.assertFalse(payload(page)["legs"][1]["call"])

    def test_flat_range_and_no_breakevens(self):
        page = self.chart(self.plan, 120, 70)
        self.assertIn("25,050 – ∞", page)
        self.assertEqual(payload(page)["roots"], [25050])
        self.assertEqual(payload(self.chart(self.plan, 130, 70))["roots"], [])

    def test_safe_title_and_non_overwrite(self):
        prices = self.prices(self.plan, 100, 70)
        title = "</title><script>alert(1)</script>"
        path = self.plan.export_payoff_chart(self.client, self.path, premiums=prices, title=title)
        self.assertEqual(path, self.path)
        html = path.read_text()
        self.assertNotIn(title, html)
        self.assertIn("&lt;script&gt;", html)
        with self.assertRaises(FileExistsError):
            self.plan.export_payoff_chart(self.client, path, premiums=prices)
        self.assertEqual(path.read_text(), html)

    def test_invalid_or_missing_inputs_leave_no_file(self):
        with self.assertRaises(ValidationError):
            self.chart(self.plan, 100, 70, title="  ")
        with self.assertRaises(ValidationError):
            self.plan.export_payoff_chart(self.client, self.path, premiums={})
        self.assertFalse(self.path.exists())

    def test_single_snapshot(self):
        prices = self.prices(self.plan, 100, 70)
        with patch.object(self.client, "_call", side_effect=AssertionError):
            self.plan.export_payoff_chart(self.client, self.path, premiums=prices)
        self.assertFalse(self.client._stream.ticks.paper.orders)
