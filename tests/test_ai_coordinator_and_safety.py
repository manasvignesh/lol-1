"""Tests for AI safety boundaries, revalidation, outage continuity, and 50-stock replay."""

from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from nse_assistant.ai.antigravity_provider import AntigravityCLIProvider, AntigravityConfig
from nse_assistant.ai.coordinator import EventDrivenIntelligenceCoordinator
from nse_assistant.ai.evaluation import summarize_mode
from nse_assistant.ai.schemas import HydrogenAssessment, MarketIntelligenceInput
from nse_assistant.analysis.ranker import DataFreshness, OpportunityCandidate
from nse_assistant.backtest.validation import QualificationStatus
from nse_assistant.market.aggregator import CandleAggregator
from nse_assistant.market.replay import generate_synthetic_session_ticks
from nse_assistant.market.universe import default_fallback_universe
from nse_assistant.models import IST
from nse_assistant.risk.daily_config import DailyTradingConfig
from nse_assistant.risk.engine import RiskAndExitEngine
from nse_assistant.storage.sqlite_store import SQLiteStore
from nse_assistant.strategies.base import TradeDirection


def _cand_and_snap(ts: datetime):
    cand = OpportunityCandidate(
        symbol="RELIANCE",
        instrument_key="NSE_EQ|INE002A01018",
        strategy_id="trend_pullback",
        direction=TradeDirection.LONG,
        detected_at_ist=ts,
        data_freshness=DataFreshness.REPLAY,
        entry_range=(2948.0, 2952.0),
        stop_loss=2930.0,
        target=2990.0,
        gross_rr_ratio=2.1,
        ranking_score=80.0,
        explanation="Test",
        expires_at_ist=ts + timedelta(minutes=10),
        invalidation_condition="SL",
        invalidation_price=2930.0,
    )
    snap = MarketIntelligenceInput(
        snapshot_id="snap-1",
        candidate_id="cand-1",
        symbol="RELIANCE",
        instrument_key="NSE_EQ|INE002A01018",
        market_timestamp_ist=ts,
        data_freshness=DataFreshness.REPLAY,
        strategy_id="trend_pullback",
        strategy_qualification=QualificationStatus.BLOCKED,
        entry_range=(2948.0, 2952.0),
        stop_loss=2930.0,
        target=2990.0,
        estimated_charges_inr=48.0,
        net_rr_ratio=2.1,
        risk_eligible=True,
    )
    return cand, snap


@pytest.mark.asyncio
async def test_post_ai_revalidation_blocks_stale_moved_price_and_risk_override():
    ts = datetime(2026, 11, 27, 10, 0, tzinfo=IST)
    cand, snap = _cand_and_snap(ts)
    provider = AntigravityCLIProvider(AntigravityConfig(cooldown_sec=0.0))
    coord = EventDrivenIntelligenceCoordinator(provider)

    ai_ok = HydrogenAssessment(
        candidate_id="cand-1",
        snapshot_id="snap-1",
        assessed_at_ist=ts,
        assessment="SUPPORT",
        relative_rank=1,
        explanation="Mocked support",
    )

    with patch.object(provider, "assess_candidate", new=AsyncMock(return_value=(ai_ok, None))):
        # 1. Price moved below SL during inference -> MUST discard AI SUPPORT
        d_moved = await coord.evaluate_shortlist(
            snapshot=snap,
            candidate=cand,
            latest_price=2925.0,
            current_freshness=DataFreshness.REPLAY,
            available_capital_inr=100_000.0,
            required_capital_inr=10_000.0,
            now_ist=ts + timedelta(seconds=5),
        )
        assert d_moved.revalidated_safe is False
        assert "stop-loss" in d_moved.revalidation_reason

        # 2. Data became STALE during inference -> MUST discard
        d_stale = await coord.evaluate_shortlist(
            snapshot=snap,
            candidate=cand,
            latest_price=2950.0,
            current_freshness=DataFreshness.STALE,
            available_capital_inr=100_000.0,
            required_capital_inr=10_000.0,
            now_ist=ts + timedelta(seconds=5),
        )
        assert d_stale.revalidated_safe is False

        # 3. AI cannot override insufficient capital
        d_cap = await coord.evaluate_shortlist(
            snapshot=snap,
            candidate=cand,
            latest_price=2950.0,
            current_freshness=DataFreshness.REPLAY,
            available_capital_inr=500.0,
            required_capital_inr=10_000.0,
            now_ist=ts + timedelta(seconds=5),
        )
        assert d_cap.revalidated_safe is False


@pytest.mark.asyncio
async def test_ai_outage_allows_independent_exit_monitoring_and_50_stock_replay(tmp_path: Path):
    instruments = default_fallback_universe()
    ticks = generate_synthetic_session_ticks(instruments, minutes=10, ticks_per_minute=2)
    agg = CandleAggregator()
    store = SQLiteStore(tmp_path / "p5_sim.db")
    day = ticks[0].timestamp_ist.date()
    cfg = DailyTradingConfig(session_date=day, daily_capital_inr=100_000.0, mode="research_paper")
    risk_eng = RiskAndExitEngine(store, cfg)

    # Provider has no CLI installed -> simulates AI outage
    provider = AntigravityCLIProvider(AntigravityConfig(cli_binary="nonexistent_agy_bin"))
    coord = EventDrivenIntelligenceCoordinator(provider)

    latest_prices: dict[str, float] = {}
    for t in ticks:
        latest_prices[t.instrument_key] = t.ltp
        agg.process_tick(t)
        risk_eng.monitor_positions(latest_prices, t.timestamp_ist)

    cand, snap = _cand_and_snap(ticks[-1].timestamp_ist)
    decision = await coord.evaluate_shortlist(
        snapshot=snap,
        candidate=cand,
        latest_price=2950.0,
        current_freshness=DataFreshness.REPLAY,
        available_capital_inr=100_000.0,
        required_capital_inr=10_000.0,
        now_ist=ticks[-1].timestamp_ist,
    )
    assert decision.advisory_mode == "DETERMINISTIC_ONLY"
    assert decision.revalidated_safe is True
    assert decision.ai_unavailable_reason is not None

    summary = summarize_mode("Mode_A_Deterministic_Fallback", [decision], quota_consumed=0)
    assert summary.ai_unavailable_count == 1
    store.close()
