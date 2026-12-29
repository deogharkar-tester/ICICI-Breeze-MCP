"""Offline Phase 8 validation on deterministic candles, without credentials."""
import pandas as pd

from breezex import IndicatorEngine


def sample():
    close = pd.Series([100 + (i * 13 % 29) / 4 for i in range(120)])
    return pd.DataFrame({
        "timestamp": pd.date_range("2026-01-05 09:15", periods=60, freq="min").append(
            pd.date_range("2026-01-06 09:15", periods=60, freq="min")),
        "open": close - 0.25, "high": close + 1, "low": close - 1, "close": close,
        "volume": [100 + i for i in range(120)], "is_closed": True,
    })


def main():
    cached, fresh = IndicatorEngine(), IndicatorEngine()
    fresh.configure_indicator_cache(max_entries=0)
    bars = sample()
    original = bars.copy()
    bars.loc[119, "is_closed"] = False
    names = cached.get_supported_indicators()
    for name in names:
        params = {"left": "close", "right": 103} if name in ("CROSSOVER", "CROSSUNDER") else {}
        expected = fresh.calculate_indicator(original, name, **params)
        compare = pd.testing.assert_series_equal if expected.ndim == 1 else pd.testing.assert_frame_equal
        for n in (60, 91, 120):
            actual = cached.calculate_indicator(original.iloc[:n], name, **params)
            compare(actual, expected.iloc[:n], check_exact=True, obj=name)
        closed = cached.calculate_indicator(bars, name, completed_only=True, **params)
        compare(closed.iloc[:-1], expected.iloc[:-1], check_exact=True, obj=name)
        if not closed.tail(1).isna().to_numpy().all():
            raise AssertionError(f"{name} included a running bar")
    print(f"PASS {len(names)} built-ins across session boundaries, prefixes and open-bar exclusion")


if __name__ == "__main__":
    main()
