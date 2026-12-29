"""Declarative, index-aligned strategy rules. No code or order execution."""
import operator
from collections.abc import Mapping

from .exceptions import ValidationError
from .indicators import _cross, _name, _source, _threshold

_COMPARISONS = {">": operator.gt, ">=": operator.ge, "<": operator.lt,
                "<=": operator.le, "==": operator.eq, "!=": operator.ne}


def _flag(frame, name):
    import pandas as pd
    key = _name(name).lower()
    if key not in frame or not pd.api.types.is_bool_dtype(frame[key]):
        raise ValidationError("A standalone condition requires a boolean column.")
    return frame[key].astype("boolean")


def _comparison(frame, left, op, right):
    if not isinstance(op, str):
        raise ValidationError("Use a comparison operator.")
    op = op.strip().lower()
    if op in ("crossover", "crossunder"):
        return _cross(op == "crossover", frame, left, right)
    if op not in _COMPARISONS:
        raise ValidationError("Use >, >=, <, <=, ==, !=, crossover or crossunder.")
    if isinstance(right, bool):
        if op not in ("==", "!="):
            raise ValidationError("Use == or != with boolean flags.")
        return _COMPARISONS[op](_flag(frame, left), right)
    a = _source(frame, left, "Condition")
    valid = a.notna()
    if isinstance(right, str):
        b = _source(frame, right, "Condition")
        valid &= b.notna()
    else:
        b = _threshold(right)
    return _COMPARISONS[op](a, b).astype("boolean").where(valid)


def evaluate(frame, conditions, logic="AND", depth=0):
    """Evaluate every branch so a matching rule cannot mask invalid input."""
    if depth > 32:
        raise ValidationError("Too many nested condition groups.")
    if not isinstance(logic, str) or logic.strip().upper() not in ("AND", "OR"):
        raise ValidationError("Use AND or OR logic.")
    if isinstance(conditions, str):
        return _flag(frame, conditions)
    if isinstance(conditions, tuple):
        if len(conditions) != 3:
            raise ValidationError("Use a (column, operator, value) tuple.")
        return _comparison(frame, *conditions)
    if isinstance(conditions, Mapping):
        if set(conditions) == {"left", "op", "right"}:
            return _comparison(frame, conditions["left"], conditions["op"], conditions["right"])
        if len(conditions) != 1:
            raise ValidationError("Supply one AND or OR group.")
        logic, conditions = next(iter(conditions.items()))
        if not isinstance(logic, str) or logic.strip().upper() not in ("AND", "OR"):
            raise ValidationError("Use AND or OR logic.")
    if not isinstance(conditions, list) or not conditions:
        raise ValidationError("Supply a nonempty list of conditions.")
    combine = operator.and_ if logic.strip().upper() == "AND" else operator.or_
    result = evaluate(frame, conditions[0], depth=depth+1)
    for condition in conditions[1:]:
        result = combine(result, evaluate(frame, condition, depth=depth+1))
    return result


def generate(frame, buy_conditions, sell_conditions):
    import pandas as pd
    if buy_conditions is None and sell_conditions is None:
        raise ValidationError("Supply buy or sell conditions.")
    def side(rules):
        if rules is None:
            return pd.Series(False, index=frame.index, dtype="boolean")
        return evaluate(frame, rules)

    buy, sell = side(buy_conditions), side(sell_conditions)
    result = pd.Series("HOLD", index=frame.index, dtype="string", name="SIGNAL")
    result.loc[buy & ~sell] = "BUY"
    result.loc[sell & ~buy] = "SELL"
    result.loc[buy & sell] = "CONFLICT"
    return result.where(buy.notna() & sell.notna())
