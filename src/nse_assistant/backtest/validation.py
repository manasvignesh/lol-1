"""Statistical validation, walk-forward evaluation, and strategy qualification."""

import math
import random
from collections import defaultdict
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field

from nse_assistant.backtest.simulator import BacktestResult, TradeRecord
from nse_assistant.models import CandleBar


class QualificationStatus(StrEnum):
    PASSED = "PASSED"
    INCONCLUSIVE = "INCONCLUSIVE"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"


class QualificationThresholds(BaseModel):
    """Predefined objective gates frozen before evaluating holdout data."""

    min_trades: int = 30
    min_net_profit_factor: float = 1.25
    max_drawdown_pct: float = 15.0
    min_bootstrap_ci_lower_inr: float = 0.0
    min_walk_forward_positive_ratio: float = 0.60


class PerformanceMetrics(BaseModel):
    """Comprehensive performance report for a backtest run."""

    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    win_rate_pct: float = 0.0
    avg_win_inr: float = 0.0
    avg_loss_inr: float = 0.0
    gross_pnl_inr: float = 0.0
    net_pnl_inr: float = 0.0
    total_charges_inr: float = 0.0
    profit_factor: float = 0.0
    expected_net_pnl_per_trade_inr: float = 0.0
    max_drawdown_inr: float = 0.0
    max_drawdown_pct: float = 0.0
    max_consecutive_losses: int = 0
    sharpe_ratio: float | None = None
    sortino_ratio: float | None = None
    avg_capital_utilization_pct: float = 0.0
    bootstrap_ci_95_inr: tuple[float, float] | None = None
    monte_carlo_p95_dd_pct: float | None = None
    daily_returns_inr: dict[str, float] = Field(default_factory=dict)
    monthly_returns_inr: dict[str, float] = Field(default_factory=dict)
    stock_wise_net_pnl: dict[str, float] = Field(default_factory=dict)
    strategy_wise_net_pnl: dict[str, float] = Field(default_factory=dict)


def compute_metrics(
    result: BacktestResult,
    bootstrap_samples: int = 500,
    seed: int = 42,
) -> PerformanceMetrics:
    """Compute all required profitability, risk, and distribution metrics."""
    trades = result.trades
    if not trades:
        return PerformanceMetrics()

    net_pnls = [t.costs.net_pnl for t in trades]
    gross_pnls = [t.costs.gross_pnl for t in trades]
    charges = [t.costs.total_charges_and_friction for t in trades]

    wins = [p for p in net_pnls if p > 0]
    losses = [p for p in net_pnls if p <= 0]

    gross_profit = sum(wins)
    gross_loss_abs = abs(sum(losses))
    pf = (gross_profit / gross_loss_abs) if gross_loss_abs > 0 else (99.0 if gross_profit > 0 else 0.0)

    # Equity curve drawdown & consecutive losses
    peak = result.config.initial_capital
    equity = result.config.initial_capital
    max_dd_inr = 0.0
    max_dd_pct = 0.0
    consec = 0
    max_consec = 0

    daily: dict[str, float] = defaultdict(float)
    monthly: dict[str, float] = defaultdict(float)
    by_stock: dict[str, float] = defaultdict(float)
    by_strat: dict[str, float] = defaultdict(float)

    for t in trades:
        p = t.costs.net_pnl
        equity += p
        if equity > peak:
            peak = equity
        dd = peak - equity
        if dd > max_dd_inr:
            max_dd_inr = dd
            max_dd_pct = (dd / peak * 100.0) if peak > 0 else 0.0

        if p <= 0:
            consec += 1
            max_consec = max(max_consec, consec)
        else:
            consec = 0

        daily[t.exit_ts_ist.date().isoformat()] += p
        monthly[t.exit_ts_ist.strftime("%Y-%m")] += p
        by_stock[t.symbol] += p
        by_strat[t.strategy_id] += p

    # Sharpe & Sortino on daily returns when statistically appropriate (>= 10 days)
    sharpe = None
    sortino = None
    d_vals = list(daily.values())
    if len(d_vals) >= 10:
        mean_d = sum(d_vals) / len(d_vals)
        var_d = sum((x - mean_d) ** 2 for x in d_vals) / (len(d_vals) - 1)
        std_d = math.sqrt(var_d)
        if std_d > 0:
            sharpe = round((mean_d / std_d) * math.sqrt(252), 3)
        downside = [x for x in d_vals if x < 0]
        if downside:
            down_std = math.sqrt(sum(x * x for x in downside) / len(downside))
            if down_std > 0:
                sortino = round((mean_d / down_std) * math.sqrt(252), 3)

    # Bootstrap 95% CI for mean expectancy & Monte Carlo 95th percentile max DD
    rng = random.Random(seed)
    boot_means: list[float] = []
    mc_dds: list[float] = []
    n = len(net_pnls)
    if n >= 5:
        for _ in range(bootstrap_samples):
            sample = [rng.choice(net_pnls) for _ in range(n)]
            boot_means.append(sum(sample) / n)
            eq = result.config.initial_capital
            pk = eq
            mdd = 0.0
            for val in sample:
                eq += val
                pk = max(pk, eq)
                mdd = max(mdd, (pk - eq) / pk * 100.0 if pk > 0 else 0.0)
            mc_dds.append(mdd)
        boot_means.sort()
        mc_dds.sort()
        ci = (round(boot_means[int(0.025 * len(boot_means))], 2), round(boot_means[int(0.975 * len(boot_means))], 2))
        mc_p95 = round(mc_dds[int(0.95 * len(mc_dds))], 2)
    else:
        ci = None
        mc_p95 = None

    avg_util = sum(t.capital_allocated for t in trades) / len(trades) / result.config.initial_capital * 100.0

    return PerformanceMetrics(
        total_trades=len(trades),
        winning_trades=len(wins),
        losing_trades=len(losses),
        win_rate_pct=round(len(wins) / len(trades) * 100.0, 2),
        avg_win_inr=round(sum(wins) / len(wins), 2) if wins else 0.0,
        avg_loss_inr=round(sum(losses) / len(losses), 2) if losses else 0.0,
        gross_pnl_inr=round(sum(gross_pnls), 2),
        net_pnl_inr=round(sum(net_pnls), 2),
        total_charges_inr=round(sum(charges), 2),
        profit_factor=round(pf, 3),
        expected_net_pnl_per_trade_inr=round(sum(net_pnls) / len(net_pnls), 2),
        max_drawdown_inr=round(max_dd_inr, 2),
        max_drawdown_pct=round(max_dd_pct, 2),
        max_consecutive_losses=max_consec,
        sharpe_ratio=sharpe,
        sortino_ratio=sortino,
        avg_capital_utilization_pct=round(avg_util, 2),
        bootstrap_ci_95_inr=ci,
        monte_carlo_p95_dd_pct=mc_p95,
        daily_returns_inr={k: round(v, 2) for k, v in daily.items()},
        monthly_returns_inr={k: round(v, 2) for k, v in monthly.items()},
        stock_wise_net_pnl={k: round(v, 2) for k, v in by_stock.items()},
        strategy_wise_net_pnl={k: round(v, 2) for k, v in by_strat.items()},
    )


def chronological_split(
    bars: list[CandleBar],
    train_frac: float = 0.6,
    val_frac: float = 0.2,
) -> tuple[list[CandleBar], list[CandleBar], list[CandleBar]]:
    """Split bars strictly chronologically into train, validation, and untouched holdout."""
    ordered = sorted(bars, key=lambda b: b.ts_ist)
    timestamps = sorted({b.ts_ist for b in ordered})
    if len(timestamps) < 3:
        return ordered, [], []
    i1 = int(len(timestamps) * train_frac)
    i2 = int(len(timestamps) * (train_frac + val_frac))
    t_val_start = timestamps[min(i1, len(timestamps) - 1)]
    t_test_start = timestamps[min(i2, len(timestamps) - 1)]

    train = [b for b in ordered if b.ts_ist < t_val_start]
    val = [b for b in ordered if t_val_start <= b.ts_ist < t_test_start]
    holdout = [b for b in ordered if b.ts_ist >= t_test_start]
    return train, val, holdout


def qualify_strategy(
    metrics: PerformanceMetrics,
    *,
    has_real_historical_data: bool,
    walk_forward_positive_ratio: float = 0.0,
    thresholds: QualificationThresholds | None = None,
) -> tuple[QualificationStatus, str]:
    """Classify a strategy using predefined thresholds; never passes without real data."""
    if not has_real_historical_data:
        return (
            QualificationStatus.BLOCKED,
            "Blocked: real 12-month Upstox historical NSE data unavailable (no credentials).",
        )

    th = thresholds or QualificationThresholds()
    if metrics.total_trades < th.min_trades:
        return (
            QualificationStatus.INCONCLUSIVE,
            f"Inconclusive: only {metrics.total_trades} trades (minimum {th.min_trades} required).",
        )
    if metrics.net_pnl_inr <= 0 or metrics.profit_factor < th.min_net_profit_factor:
        return (
            QualificationStatus.FAILED,
            f"Failed: net P&L={metrics.net_pnl_inr:.2f}, PF={metrics.profit_factor:.2f} < {th.min_net_profit_factor}.",
        )
    if metrics.max_drawdown_pct > th.max_drawdown_pct:
        return (
            QualificationStatus.FAILED,
            f"Failed: max drawdown {metrics.max_drawdown_pct:.2f}% > {th.max_drawdown_pct:.2f}%.",
        )
    if metrics.bootstrap_ci_95_inr is None or metrics.bootstrap_ci_95_inr[0] <= th.min_bootstrap_ci_lower_inr:
        return (
            QualificationStatus.INCONCLUSIVE,
            f"Inconclusive: bootstrap 95% CI {metrics.bootstrap_ci_95_inr} includes <= 0.",
        )
    if walk_forward_positive_ratio < th.min_walk_forward_positive_ratio:
        return (
            QualificationStatus.FAILED,
            f"Failed: walk-forward positive fold ratio {walk_forward_positive_ratio:.2f} < {th.min_walk_forward_positive_ratio:.2f}.",
        )
    return QualificationStatus.PASSED, "Passed all statistical, drawdown, and walk-forward gates."
