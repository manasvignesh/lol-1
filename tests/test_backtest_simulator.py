"""Tests for event-driven backtester: delays, slippage, SL gaps, ambiguous bars, capital, EOD, and qualification."""

from datetime import datetime, time, timedelta

from nse_assistant.analysis.context import MarketContext, MarketRegime, StockContext
from nse_assistant.backtest.simulator import BacktestConfig, EventDrivenBacktester, ExitReason
from nse_assistant.backtest.validation import (
    PerformanceMetrics,
    QualificationStatus,
    chronological_split,
    compute_metrics,
    qualify_strategy,
)
from nse_assistant.models import IST, CandleBar, InstrumentInfo, Timeframe
from nse_assistant.strategies.base import StrategyProposal, TradeDirection

INST = InstrumentInfo(symbol="RELIANCE", instrument_key="NSE_EQ|INE002A01018", sector="ENERGY")


class _ScriptedOneShotStrategy:
    """Test strategy that emits exactly one LONG proposal at a target timestamp."""

    strategy_id = "scripted_test"
    enabled = True
    requires_completed_candle = True
    suitable_regimes = tuple(MarketRegime)

    def __init__(self, trigger_ts: datetime, sl: float, target: float) -> None:
        self.trigger_ts = trigger_ts
        self.sl = sl
        self.target = target
        self.fired = False

    def evaluate(
        self, stock_ctx: StockContext, market_ctx: MarketContext, completed_bars_1m: list[CandleBar]
    ) -> StrategyProposal | None:
        s1 = stock_ctx.snap_1m
        if self.fired or s1 is None or s1.ts_ist != self.trigger_ts:
            return None
        self.fired = True
        return StrategyProposal(
            instrument_key=INST.instrument_key,
            symbol=INST.symbol,
            strategy_id=self.strategy_id,
            direction=TradeDirection.LONG,
            detected_at_ist=s1.ts_ist,
            entry_low=s1.close - 5.0,
            entry_high=s1.close + 5.0,
            stop_loss=self.sl,
            target=self.target,
            gross_rr_ratio=2.5,
            invalidation_price=self.sl,
            invalidation_condition="SL hit",
            expires_at_ist=s1.ts_ist + timedelta(minutes=10),
            suitable_regimes=[MarketRegime.RANGING, MarketRegime.UNKNOWN],
            explanation="Scripted test",
        )


def _bar(ts: datetime, o: float, h: float, l: float, c: float) -> CandleBar:
    return CandleBar(
        instrument_key=INST.instrument_key,
        timeframe=Timeframe.M1,
        ts_ist=ts,
        open=o,
        high=h,
        low=l,
        close=c,
        volume=1000,
        is_complete=True,
    )


def test_ambiguous_candle_and_gap_through_sl_and_delay_sensitivity():
    t0 = datetime(2026, 11, 27, 10, 0, tzinfo=IST)
    t1 = t0 + timedelta(minutes=1)
    t2 = t0 + timedelta(minutes=2)

    # 1. Ambiguous candle touching both SL (990) and Target (1020) -> conservative SL first
    bars_ambig = [
        _bar(t0, 1000, 1002, 999, 1000),
        _bar(t1, 1000, 1004, 999, 1001),  # entry bar
        _bar(t2, 1001, 1025, 985, 1015),  # touches both SL & target!
    ]
    bt = EventDrivenBacktester(BacktestConfig(slippage_pct=0.0, half_spread_pct=0.0, reaction_delay_sec=0))
    res_ambig = bt.run(bars_ambig, [INST], strategies=[_ScriptedOneShotStrategy(t0, sl=990.0, target=1020.0)])
    assert len(res_ambig.trades) == 1
    assert res_ambig.trades[0].exit_reason == ExitReason.STOP_LOSS_AMBIGUOUS
    assert res_ambig.trades[0].exit_price == 990.0

    # 2. Gap down through SL on open -> fills at bar.open (975), worse than SL (990)
    bars_gap = [
        _bar(t0, 1000, 1002, 999, 1000),
        _bar(t1, 1000, 1004, 999, 1001),
        _bar(t2, 975, 980, 970, 978),
    ]
    res_gap = bt.run(bars_gap, [INST], strategies=[_ScriptedOneShotStrategy(t0, sl=990.0, target=1020.0)])
    assert res_gap.trades[0].exit_reason == ExitReason.STOP_LOSS_GAP
    assert res_gap.trades[0].exit_price == 975.0

    # 3. Reaction delay 60s produces higher (worse) entry price than 1s on rising entry bar
    bt_fast = EventDrivenBacktester(BacktestConfig(reaction_delay_sec=1, slippage_pct=0.0, half_spread_pct=0.0))
    bt_slow = EventDrivenBacktester(BacktestConfig(reaction_delay_sec=60, slippage_pct=0.0, half_spread_pct=0.0))
    r1 = bt_fast.run(bars_ambig, [INST], strategies=[_ScriptedOneShotStrategy(t0, sl=990.0, target=1020.0)])
    r60 = bt_slow.run(bars_ambig, [INST], strategies=[_ScriptedOneShotStrategy(t0, sl=990.0, target=1020.0)])
    assert r60.trades[0].entry_price > r1.trades[0].entry_price


def test_insufficient_capital_and_eod_closure_and_reproducibility():
    t0 = datetime(2026, 11, 27, 15, 18, tzinfo=IST)
    t1 = datetime(2026, 11, 27, 15, 19, tzinfo=IST)
    t_eod = datetime(2026, 11, 27, 15, 20, tzinfo=IST)

    bars = [
        _bar(t0, 1000, 1002, 999, 1000),
        _bar(t1, 1000, 1002, 999, 1001),
        _bar(t_eod, 1001, 1005, 1000, 1004),
    ]

    # Insufficient capital (Rs 500 < Rs 1000 share price) -> 0 trades
    bt_poor = EventDrivenBacktester(BacktestConfig(initial_capital=500.0))
    res_poor = bt_poor.run(bars, [INST], strategies=[_ScriptedOneShotStrategy(t0, sl=990.0, target=1050.0)])
    assert len(res_poor.trades) == 0
    assert res_poor.signals_skipped_capital == 1

    # Sufficient capital -> forced EOD closure at 15:20 IST, reproducible across runs
    bt_ok = EventDrivenBacktester(BacktestConfig(initial_capital=100_000.0, eod_square_off_time=time(15, 20)))
    res1 = bt_ok.run(bars, [INST], strategies=[_ScriptedOneShotStrategy(t0, sl=990.0, target=1050.0)])
    res2 = bt_ok.run(bars, [INST], strategies=[_ScriptedOneShotStrategy(t0, sl=990.0, target=1050.0)])
    assert len(res1.trades) == 1
    assert res1.trades[0].exit_reason == ExitReason.EOD_CLOSE
    assert res1.final_capital == res2.final_capital
    assert compute_metrics(res1).net_pnl_inr == compute_metrics(res2).net_pnl_inr


def test_chronological_split_and_qualification_framework():
    t0 = datetime(2026, 11, 16, 9, 15, tzinfo=IST)
    bars = [
        _bar(t0 + timedelta(days=d, minutes=m), 100, 101, 99, 100)
        for d in range(10)
        for m in (0, 5)
    ]
    train, val, holdout = chronological_split(bars, 0.6, 0.2)
    assert train[-1].ts_ist < val[0].ts_ist < holdout[0].ts_ist
    assert train[-1].ts_ist.date() < val[0].ts_ist.date() < holdout[0].ts_ist.date()

    m_good = PerformanceMetrics(
        total_trades=45,
        winning_trades=26,
        losing_trades=19,
        net_pnl_inr=12500.0,
        profit_factor=1.55,
        max_drawdown_pct=6.2,
        bootstrap_ci_95_inr=(120.0, 420.0),
    )
    # Must be BLOCKED without real historical data
    st_blk, _ = qualify_strategy(m_good, has_real_historical_data=False, walk_forward_positive_ratio=0.8)
    assert st_blk == QualificationStatus.BLOCKED

    # PASSED only when real historical data + all gates met
    st_pass, _ = qualify_strategy(m_good, has_real_historical_data=True, walk_forward_positive_ratio=0.8)
    assert st_pass == QualificationStatus.PASSED

    # INCONCLUSIVE when < 30 trades
    m_small = m_good.model_copy(update={"total_trades": 12})
    st_inc, _ = qualify_strategy(m_small, has_real_historical_data=True, walk_forward_positive_ratio=0.8)
    assert st_inc == QualificationStatus.INCONCLUSIVE
