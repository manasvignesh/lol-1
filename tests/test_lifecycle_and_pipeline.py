"""Tests for signal lifecycle FSM, no look-ahead bias, 50-stock replay, and latency."""

from datetime import datetime, timedelta

import pytest

from nse_assistant.analysis.lifecycle import SignalLifecycleManager, SignalState
from nse_assistant.analysis.pipeline import AnalysisPipeline
from nse_assistant.analysis.ranker import DataFreshness, OpportunityCandidate
from nse_assistant.config import Settings
from nse_assistant.engine import MarketMonitorEngine
from nse_assistant.models import IST
from nse_assistant.strategies.base import TradeDirection


def _candidate(ts: datetime, invalidation: float = 990.0, ttl_min: int = 10) -> OpportunityCandidate:
    return OpportunityCandidate(
        symbol="RELIANCE",
        instrument_key="NSE_EQ|INE002A01018",
        strategy_id="trend_pullback",
        direction=TradeDirection.LONG,
        detected_at_ist=ts,
        data_freshness=DataFreshness.REPLAY,
        entry_range=(1000.0, 1002.0),
        stop_loss=990.0,
        target=1020.0,
        gross_rr_ratio=2.0,
        ranking_score=75.0,
        explanation="Test setup",
        expires_at_ist=ts + timedelta(minutes=ttl_min),
        invalidation_condition="Close below 990",
        invalidation_price=invalidation,
    )


def test_signal_lifecycle_dedup_invalidation_and_expiry():
    t0 = datetime(2026, 11, 27, 10, 0, tzinfo=IST)
    mgr = SignalLifecycleManager(cooldown_minutes=15, require_confirmation_bar=True)

    cand = _candidate(t0)
    promoted = mgr.submit_candidates([cand], now_ist=t0)
    assert len(promoted) == 1
    assert promoted[0].state == SignalState.AWAITING_CONFIRMATION

    # Duplicate submission suppressed
    assert mgr.submit_candidates([cand], now_ist=t0 + timedelta(minutes=1)) == []

    # Confirmation on next bar -> QUALIFIED
    trans = mgr.update_market_state(
        {"NSE_EQ|INE002A01018": 1003.0},
        now_ist=t0 + timedelta(minutes=1),
        freshness=DataFreshness.REPLAY,
    )
    assert len(trans) == 1
    assert trans[0].state == SignalState.QUALIFIED

    # Price breaches invalidation -> INVALIDATED
    inv = mgr.update_market_state(
        {"NSE_EQ|INE002A01018": 988.0},
        now_ist=t0 + timedelta(minutes=2),
        freshness=DataFreshness.REPLAY,
    )
    assert len(inv) == 1
    assert inv[0].state == SignalState.INVALIDATED

    # Cooldown prevents immediate re-trigger
    assert mgr.submit_candidates([_candidate(t0 + timedelta(minutes=3))], now_ist=t0 + timedelta(minutes=3)) == []

    # Expiry check after cooldown
    t1 = t0 + timedelta(minutes=20)
    mgr.submit_candidates([_candidate(t1, ttl_min=5)], now_ist=t1)
    mgr.update_market_state({"NSE_EQ|INE002A01018": 1005.0}, now_ist=t1 + timedelta(minutes=1), freshness=DataFreshness.REPLAY)
    exp = mgr.update_market_state({"NSE_EQ|INE002A01018": 1005.0}, now_ist=t1 + timedelta(minutes=6), freshness=DataFreshness.REPLAY)
    assert len(exp) == 1
    assert exp[0].state == SignalState.EXPIRED


def test_no_lookahead_bias_on_historical_preload():
    """Verify analyzer at bar k produces identical indicators whether bars > k exist or not."""
    from nse_assistant.analysis.indicators import IndicatorConfig, TechnicalAnalyzer
    from nse_assistant.models import CandleBar, Timeframe

    t0 = datetime(2026, 11, 27, 9, 15, tzinfo=IST)
    bars = [
        CandleBar(
            instrument_key="NSE_EQ|TEST",
            timeframe=Timeframe.M5,
            ts_ist=t0 + timedelta(minutes=i * 5),
            open=100.0 + i * 0.5 - 0.5,
            high=100.0 + i * 0.5 + 1.5,
            low=100.0 + i * 0.5 - 1.5,
            close=100.0 + i * 0.5,
            volume=1000,
            is_complete=True,
        )
        for i in range(80)
    ]

    a_prefix = TechnicalAnalyzer(IndicatorConfig(min_warmup_bars=30))
    snap_prefix = a_prefix.preload_bars(bars[:50])

    a_step = TechnicalAnalyzer(IndicatorConfig(min_warmup_bars=30))
    snap_at_50 = None
    for idx, b in enumerate(bars):
        s = a_step.update(b)
        if idx == 49:
            snap_at_50 = s

    assert snap_prefix is not None and snap_at_50 is not None
    assert snap_prefix.rsi == snap_at_50.rsi
    assert snap_prefix.ema_mid == snap_at_50.ema_mid


@pytest.mark.asyncio
async def test_phase2_50_stocks_full_replay_pipeline(tmp_path):
    settings = Settings(db_path=tmp_path / "p2_replay.db", mode="replay")
    engine = MarketMonitorEngine(settings)
    engine.initialize(sync_universe=False)

    # 60 minutes * 4 ticks/min * 50 stocks = 12,000 ticks -> warms up 1m & 5m indicators
    await engine.run_replay(minutes=60, speed=0.0)
    health = engine.snapshot_health()

    assert health.monitored_count == 50
    assert health.ticks_received == 12000
    assert health.analysis_latency_ms < 500.0
    assert engine.analysis.last_market_context is not None
    engine.shutdown()
