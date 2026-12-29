"""Descriptive backtest statistics on net trades and observed session equity."""
from decimal import Decimal, ROUND_CEILING

from ..charges import _amount
from ..exceptions import ValidationError

ZERO = Decimal(0)


def _trade_metrics(closed):
    wins = [p for p in closed if p > 0]
    losses = [-p for p in closed if p < 0]
    avg_win = sum(wins) / len(wins) if wins else None
    avg_loss = sum(losses) / len(losses) if losses else None
    streak = longest_win = longest_loss = 0
    for pnl in closed:
        if pnl > 0:
            streak = max(0, streak) + 1
        elif pnl < 0:
            streak = min(0, streak) - 1
        else:
            streak = 0
        longest_win = max(longest_win, streak)
        longest_loss = max(longest_loss, -streak)
    return dict(profit_factor=sum(wins, ZERO) / sum(losses) if losses else None,
                average_win=avg_win, average_loss=avg_loss,
                payoff_ratio=avg_win / avg_loss if wins and losses else None,
                expectancy=sum(closed) / len(closed) if closed else None,
                max_consecutive_wins=longest_win, max_consecutive_losses=longest_loss)


def _return_metrics(returns, periods, rate):
    metrics = dict(annualized_return_pct=None, annualized_volatility_pct=None,
                   sharpe_ratio=None, sortino_ratio=None, best_day_pct=None,
                   worst_day_pct=None, historical_var_95_pct=None, historical_cvar_95_pct=None)
    if not returns or None in returns:
        return metrics
    n = len(returns)
    metrics.update(best_day_pct=max(returns) * 100, worst_day_pct=min(returns) * 100)
    if n >= 20:
        # Empirical 5th percentile and mean of the worst 5% probability mass.
        ordered = sorted(returns)
        mass = Decimal(n) / 20
        index = int(mass.to_integral_value(rounding=ROUND_CEILING)) - 1
        tail = sum(ordered[:index], ZERO) + (mass - index) * ordered[index]
        metrics.update(historical_var_95_pct=-100 * ordered[index],
                       historical_cvar_95_pct=-100 * tail / mass)
    if n < 2:
        return metrics
    mean = returns[0] if min(returns) == max(returns) else sum(returns) / n
    volatility = (sum((r - mean) ** 2 for r in returns) / (n - 1)).sqrt()
    hurdle = (1 + rate / 100) ** (Decimal(1) / periods) - 1
    downside = (sum(min(ZERO, r - hurdle) ** 2 for r in returns) / n).sqrt()
    scale = Decimal(periods).sqrt()
    metrics.update(annualized_volatility_pct=volatility * scale * 100,
                   sharpe_ratio=(mean - hurdle) * scale / volatility if volatility else None,
                   sortino_ratio=(mean - hurdle) * scale / downside if downside else None)
    return metrics


def performance(summary, closed, equity, daily, periods, risk_free_pct):
    """Enrich the existing report tables without changing the eight-file export."""
    if type(periods) is not int or not 1 <= periods <= 366:
        raise ValidationError("Use 1 to 366 sessions per year.")
    rate = _amount(risk_free_pct, "risk_free_pct", percent=True)
    returns = [change / start if start > 0 else None
               for change, start in zip(daily.equity_change, daily.opening_equity)]
    daily["return_pct"] = [r * 100 if r is not None else None for r in returns]
    durations = []
    underwater = 0
    for depth in equity.drawdown:
        underwater = underwater + 1 if depth > 0 else 0
        durations.append(underwater)
    equity["underwater_bars"] = durations
    metrics = _return_metrics(returns, periods, rate)
    n = len(returns)
    if n >= 2 and None not in returns and summary["closing_equity"] > 0:
        growth = summary["closing_equity"] / summary["initial_capital"]
        metrics["annualized_return_pct"] = (growth ** (Decimal(periods) / n) - 1) * 100
    annual = metrics["annualized_return_pct"]
    drawdown = summary["max_drawdown_pct"]
    metrics.update(sessions=n, sessions_per_year=periods, risk_free_pct=rate,
                   max_underwater_bars=max(durations), current_underwater_bars=underwater,
                   calmar_ratio=annual / drawdown if annual is not None and drawdown else None,
                   recovery_factor=summary["mtm_pnl"] / summary["max_drawdown"]
                   if summary["max_drawdown"] else None)
    metrics.update(_trade_metrics(closed))
    return metrics
