from contextlib import redirect_stdout
from io import StringIO
from unittest import TestCase

import pandas as pd

from breezex import IndicatorEngine
from checks.check_phase8 import main, sample


class Phase8Tests(TestCase):
    def test_all_builtins(self):
        with redirect_stdout(StringIO()):
            main()

    def test_independent_price_references(self):
        ta = IndicatorEngine()
        data = sample()
        prices = data.close.tolist()
        ema = ta.ema(data, 9)
        wma = ta.wma(data, 9)
        vwap = ta.vwap(data)
        for i in range(8, len(data)):
            window = prices[i-8:i+1]
            self.assertAlmostEqual(wma.iloc[i], sum(j*x for j, x in enumerate(window, 1))/45)
            # Expanded weights, independent of the production EMA recursion.
            expected = (sum(prices[:9])/9 * 0.8**(i-8)
                        + sum(0.2 * prices[j] * 0.8**(i-j) for j in range(9, i+1)))
            self.assertAlmostEqual(ema.iloc[i], expected)
            day = data.iloc[(i//60)*60:i+1]
            self.assertAlmostEqual(vwap.iloc[i], (day.close * day.volume).sum()/day.volume.sum())

    def test_mtf_signal_prefix(self):
        ta = IndicatorEngine()
        data = sample()
        def run(frame):
            results = ta.calculate_mtf_indicators(frame, [3, 5], {"ema": [2, 4]})
            return {tf: ta.generate_signal(bars, ("EMA_2", "crossover", "EMA_4"),
                                           ("EMA_2", "crossunder", "EMA_4"), completed_only=True)
                    for tf, bars in results.items()}
        full = run(data)
        for tf, signals in run(data.iloc[:82]).items():
            self.assertEqual(len(signals), 60//tf + 22//tf)
            pd.testing.assert_series_equal(signals, full[tf].iloc[:len(signals)])
