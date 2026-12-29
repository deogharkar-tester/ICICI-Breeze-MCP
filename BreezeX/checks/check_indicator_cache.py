"""Offline cache correctness and local timings. No fixed speed threshold."""
from statistics import median
from time import perf_counter

import pandas as pd
from breezex import IndicatorEngine


def measure(function, repeats=5):
    elapsed = []
    for _ in range(repeats):
        start = perf_counter()
        function()
        elapsed.append(1000 * (perf_counter() - start))
    return median(elapsed)


def main():
    bars = pd.DataFrame({"close": [100 + (i * 17 % 103) / 10 for i in range(100_000)]})
    fresh, cached = IndicatorEngine(), IndicatorEngine()
    fresh.configure_indicator_cache(max_entries=0)
    print("100,000 rows | median milliseconds | uncached | cached")
    for name in ("EMA", "WMA", "RSI", "MACD"):
        expected = fresh.calculate_indicator(bars, name)
        cached.calculate_indicator(bars, name)
        full = measure(lambda: fresh.calculate_indicator(bars, name))
        hit = measure(lambda: cached.calculate_indicator(bars, name))
        actual = cached.calculate_indicator(bars, name)
        compare = pd.testing.assert_series_equal if actual.ndim == 1 else pd.testing.assert_frame_equal
        compare(actual, expected, check_exact=True)
        print(f"{name:>36} {full:9.3f} {hit:8.3f}")
    extended = pd.concat([bars, pd.DataFrame({"close": [127.5]})], ignore_index=True)
    start = perf_counter()
    result = cached.ema(extended)
    print(f"EMA append (ms): {1000 * (perf_counter() - start):.3f}")
    pd.testing.assert_series_equal(result, fresh.ema(extended), check_exact=True)
    extended.loc[99999, "close"] = 105.25
    pd.testing.assert_series_equal(cached.ema(extended), fresh.ema(extended), check_exact=True)
    stats = cached.get_indicator_cache_stats()
    if stats["incremental"] != 1 or stats["hits"] < 20 or stats["misses"] != 5:
        raise AssertionError(stats)
    print("PASS", stats)


if __name__ == "__main__":
    main()
