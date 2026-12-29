"""Trend calculations on normalized, chronological candle frames."""
from math import isnan

from .exceptions import ValidationError
from .smoothing import _seeded_ema
from .volatility_indicators import _atr, _positive, _prices, _true_range


def supertrend(frame, period=10, multiplier=3):
    import pandas as pd
    factor = _positive(multiplier, "multiplier")
    prices = _prices(frame, close=True)
    width = factor * _atr(prices, period)
    middle = (prices.high + prices.low) / 2
    output = []
    previous = None
    for close, top, bottom in zip(prices.close, middle + width, middle - width):
        if isnan(top) or isnan(bottom):
            previous = None
            output.append((None,) * 4)
            continue
        if previous is None:
            upper, lower, direction = top, bottom, -1
        else:
            if top < upper or previous > upper:
                upper = top
            if bottom > lower or previous < lower:
                lower = bottom
            if direction == -1 and close > upper:
                direction = 1
            elif direction == 1 and close < lower:
                direction = -1
        output.append((lower if direction == 1 else upper, direction, upper, lower))
        previous = close
    return pd.DataFrame(output, index=frame.index, dtype=float, columns=[
        "SUPERTREND", "SUPERTREND_DIRECTION", "SUPERTREND_UPPER", "SUPERTREND_LOWER"])


def adx(frame, period=14):
    import pandas as pd
    prices = _prices(frame, close=True)
    up, down = prices.high.diff(), -prices.low.diff()
    valid = up.notna() & down.notna()
    atr = _seeded_ema(_true_range(prices).where(valid), period, wilder=True)

    def directional(move, other):
        movement = move.where((move > other) & (move > 0), 0).where(valid)
        smoothed = _seeded_ema(movement, period, wilder=True)
        return (100 * smoothed / atr.where(atr != 0)).mask(atr == 0, 0)

    plus, minus = directional(up, down), directional(down, up)
    total = plus + minus
    dx = (100 * (plus - minus).abs() / total.where(total != 0)).mask(total == 0, 0)
    return pd.DataFrame({"ADX": _seeded_ema(dx, period, wilder=True),
                         "PLUS_DI": plus, "MINUS_DI": minus})


def parabolic_sar(frame, step=0.02, max_step=0.2):
    import pandas as pd
    step, cap = _positive(step, "step"), _positive(max_step, "max_step")
    if not step <= cap <= 1:
        raise ValidationError("Require 0 < step <= max_step <= 1.")
    prices = _prices(frame)
    output = []
    history = []
    for high, low in zip(prices.high, prices.low):
        if isnan(high) or isnan(low):
            history.clear()
            output.append(None)
            continue
        if not history:
            output.append(None)
        elif len(history) == 1:
            h, l = history[0]
            rising = high - h >= l - low
            sar, extreme = (min(l, low), max(h, high)) if rising else (max(h, high), min(l, low))
            acceleration = step
            output.append(sar)
        else:
            (h1, l1), (h2, l2) = history
            projected = sar + acceleration * (extreme - sar)
            sar = min(projected, l1, l2) if rising else max(projected, h1, h2)
            if (rising and low < sar) or (not rising and high > sar):
                sar = max(extreme, high) if rising else min(extreme, low)
                rising = not rising
                extreme = high if rising else low
                acceleration = step
            elif (rising and high > extreme) or (not rising and low < extreme):
                extreme = high if rising else low
                acceleration = min(cap, acceleration + step)
            output.append(sar)
        history.append((high, low))
        history = history[-2:]
    return pd.Series(output, index=frame.index, dtype=float)


def aroon(frame, period=14):
    import pandas as pd
    prices = _prices(frame)
    window = min(period + 1, len(frame) + 1)
    # Reverse the window so the first match is the most recent extreme.
    up = prices.high.rolling(window).apply(lambda x: 100 * (period - x[::-1].argmax()) / period, raw=True)
    down = prices.low.rolling(window).apply(lambda x: 100 * (period - x[::-1].argmin()) / period, raw=True)
    return pd.DataFrame({"AROON_UP": up, "AROON_DOWN": down, "AROON_OSC": up - down})
