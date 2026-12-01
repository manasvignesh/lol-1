"""Tests for Phase 5.2 AsyncInferenceQueue priority, backpressure, deadlines, and sandbox flags."""

from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from nse_assistant.ai.antigravity_provider import AntigravityCLIProvider, AntigravityConfig
from nse_assistant.ai.coordinator import EventDrivenIntelligenceCoordinator
from nse_assistant.ai.queue import AsyncInferenceQueue
from nse_assistant.ai.schemas import HydrogenAssessment, MarketIntelligenceInput
from nse_assistant.analysis.ranker import DataFreshness, OpportunityCandidate
from nse_assistant.backtest.validation import QualificationStatus
from nse_assistant.models import IST
from nse_assistant.strategies.base import TradeDirection


def _item(sym: str, score: float, ts: datetime, ttl_sec: int = 120):
    cand = OpportunityCandidate(
        symbol=sym,
        instrument_key=f"NSE_EQ|{sym}",
        strategy_id="trend_pullback",
        direction=TradeDirection.LONG,
        detected_at_ist=ts,
        data_freshness=DataFreshness.REPLAY,
        entry_range=(100.0, 101.0),
        stop_loss=98.0,
        target=105.0,
        gross_rr_ratio=2.0,
        ranking_score=score,
        explanation="Test",
        expires_at_ist=ts + timedelta(minutes=15),
        invalidation_condition="SL",
        invalidation_price=98.0,
    )
    snap = MarketIntelligenceInput(
        snapshot_id=f"snap-{sym}",
        candidate_id=f"cand-{sym}",
        symbol=sym,
        instrument_key=f"NSE_EQ|{sym}",
        market_timestamp_ist=ts,
        data_freshness=DataFreshness.REPLAY,
        strategy_id="trend_pullback",
        strategy_qualification=QualificationStatus.BLOCKED,
        entry_range=(100.0, 101.0),
        stop_loss=98.0,
        target=105.0,
        estimated_charges_inr=25.0,
        net_rr_ratio=1.8,
        risk_eligible=True,
    )
    return cand, snap, ts + timedelta(seconds=ttl_sec)


@pytest.mark.asyncio
async def test_priority_queue_backpressure_and_deadline_expiry():
    now = datetime.now(IST)
    provider = AntigravityCLIProvider(AntigravityConfig(model="gemini-4-hydrogen-low", cooldown_sec=0.0))
    coord = EventDrivenIntelligenceCoordinator(provider)
    q = AsyncInferenceQueue(coord, max_queue_size=2, max_concurrent=1)

    c_low, s_low, d_low = _item("LOW", 45.0, now, ttl_sec=120)
    c_mid, s_mid, d_mid = _item("MID", 65.0, now, ttl_sec=120)
    c_high, s_high, d_high = _item("HIGH", 90.0, now, ttl_sec=120)
    c_exp, s_exp, d_exp = _item("EXPIRED", 95.0, now - timedelta(minutes=5), ttl_sec=10)

    # Expired item rejected immediately on enqueue
    assert q.enqueue(
        snapshot=s_exp, candidate=c_exp, deadline_ist=d_exp,
        latest_price_fn=lambda _: 100.5, freshness_fn=lambda: DataFreshness.REPLAY,
        available_capital_fn=lambda: 100_000.0, required_capital_inr=5000.0,
    ) is False
    assert q.dropped_deadline == 1

    # Enqueue 3 items into max_queue_size=2 -> LOW evicted by HIGH
    q.enqueue(
        snapshot=s_low, candidate=c_low, deadline_ist=d_low,
        latest_price_fn=lambda _: 100.5, freshness_fn=lambda: DataFreshness.REPLAY,
        available_capital_fn=lambda: 100_000.0, required_capital_inr=5000.0,
    )
    q.enqueue(
        snapshot=s_mid, candidate=c_mid, deadline_ist=d_mid,
        latest_price_fn=lambda _: 100.5, freshness_fn=lambda: DataFreshness.REPLAY,
        available_capital_fn=lambda: 100_000.0, required_capital_inr=5000.0,
    )
    q.enqueue(
        snapshot=s_high, candidate=c_high, deadline_ist=d_high,
        latest_price_fn=lambda _: 100.5, freshness_fn=lambda: DataFreshness.REPLAY,
        available_capital_fn=lambda: 100_000.0, required_capital_inr=5000.0,
    )
    assert q.dropped_backpressure == 1

    async def _fake_assess(snap: MarketIntelligenceInput):
        return HydrogenAssessment(
            candidate_id=snap.candidate_id,
            snapshot_id=snap.snapshot_id,
            assessed_at_ist=now,
            assessment="SUPPORT",
            relative_rank=1,
            explanation="Mocked",
        ), None

    with patch.object(provider, "assess_candidate", side_effect=_fake_assess):
        decisions = await q.drain_once(now_fn=lambda: now)

    assert [d.symbol for d in decisions] == ["HIGH", "MID"]


def test_sandbox_and_isolated_env_strip_secrets(monkeypatch):
    monkeypatch.setenv("UPSTOX_API_SECRET", "super-secret-upstox")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "super-secret-tg")
    p = AntigravityCLIProvider(AntigravityConfig(use_sandbox=True))
    env = p._isolated_env()
    assert "UPSTOX_API_SECRET" not in env
    assert "TELEGRAM_BOT_TOKEN" not in env
