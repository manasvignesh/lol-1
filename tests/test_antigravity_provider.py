"""Offline mocked tests for AntigravityCLIProvider (distinct from BLOCKED live Hydrogen calls)."""

import asyncio
import json
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from nse_assistant.ai.antigravity_provider import AntigravityCLIProvider, AntigravityConfig
from nse_assistant.ai.schemas import MarketIntelligenceInput
from nse_assistant.analysis.ranker import DataFreshness
from nse_assistant.backtest.validation import QualificationStatus
from nse_assistant.models import IST


def _snapshot(snap_id: str = "snap-1", symbol: str = "RELIANCE") -> MarketIntelligenceInput:
    return MarketIntelligenceInput(
        snapshot_id=snap_id,
        candidate_id="cand-1",
        symbol=symbol,
        instrument_key="NSE_EQ|INE002A01018",
        market_timestamp_ist=datetime(2026, 11, 27, 10, 15, tzinfo=IST),
        data_freshness=DataFreshness.REPLAY,
        indicators={"rsi_5m": 52.0, "adx_5m": 26.0},
        strategy_id="trend_pullback",
        strategy_qualification=QualificationStatus.BLOCKED,
        entry_range=(2948.0, 2952.0),
        stop_loss=2930.0,
        target=2990.0,
        estimated_charges_inr=48.0,
        net_rr_ratio=2.1,
        risk_eligible=True,
    )


def _valid_payload(snap_id: str = "snap-1", ref_rsi: float = 52.0) -> str:
    return json.dumps(
        {
            "status": "SUCCESS",
            "response": json.dumps(
                {
                    "candidate_id": "cand-1",
                    "snapshot_id": snap_id,
                    "assessed_at_ist": "2026-11-27T10:15:02+05:30",
                    "assessment": "SUPPORT",
                    "relative_rank": 1,
                    "supporting_evidence": ["RSI 52.0 in pullback zone"],
                    "contradictory_evidence": [],
                    "identified_risks": ["Strategy is BLOCKED for real-money use"],
                    "missing_information": ["Nifty 50 index feed unavailable"],
                    "referenced_values": {"rsi_5m": ref_rsi},
                    "explanation": "Consistent pullback setup in research mode.",
                }
            ),
            "usage": {"total_tokens": 1200},
        }
    )


@pytest.mark.asyncio
async def test_provider_init_success_cache_and_hallucination_guard():
    # Missing CLI -> cleanly returns unavailable without crashing
    p_missing = AntigravityCLIProvider(AntigravityConfig(cli_binary="nonexistent_agy_bin_xyz"))
    assert p_missing.is_cli_installed() is False
    res, err = await p_missing.assess_candidate(_snapshot())
    assert res is None and err is not None and "not installed" in err

    # Mocked CLI success + duplicate cache prevention
    p = AntigravityCLIProvider(AntigravityConfig(cooldown_sec=0.0))
    with (
        patch.object(p, "is_cli_installed", return_value=True),
        patch.object(p, "_invoke_cli", new=AsyncMock(return_value=_valid_payload())) as mock_cli,
    ):
        a1, err1 = await p.assess_candidate(_snapshot("snap-1"))
        assert err1 is None and a1 is not None and a1.assessment == "SUPPORT"
        assert p.requests_used == 1

        # Duplicate snapshot_id hits cache without consuming quota
        a2, err2 = await p.assess_candidate(_snapshot("snap-1"))
        assert err2 is None and a2 is not None
        assert mock_cli.call_count == 1

    # Unsupported/hallucinated factual claim rejected
    with (
        patch.object(p, "is_cli_installed", return_value=True),
        patch.object(
            p, "_invoke_cli", new=AsyncMock(return_value=_valid_payload("snap-bad", ref_rsi=99.9))
        ),
    ):
        a_bad, err_bad = await p.assess_candidate(_snapshot("snap-bad", symbol="INFY"))
        assert a_bad is None and err_bad is not None and "Unsupported" in err_bad


@pytest.mark.asyncio
async def test_invalid_json_auth_quota_timeout_and_circuit_breaker():
    cfg = AntigravityConfig(
        cooldown_sec=0.0, max_retries=0, circuit_failure_threshold=2, circuit_cooldown_sec=60.0
    )
    p = AntigravityCLIProvider(cfg)

    with patch.object(p, "is_cli_installed", return_value=True):
        # 1. Invalid JSON
        with patch.object(p, "_invoke_cli", new=AsyncMock(return_value="{not json")):
            a, err = await p.assess_candidate(_snapshot("s1", "S1"))
            assert a is None and "Malformed" in (err or "")

        # 2. Timeout -> trips circuit breaker on 2nd consecutive failure
        with patch.object(p, "_invoke_cli", new=AsyncMock(side_effect=TimeoutError("timed out"))):
            a2, err2 = await p.assess_candidate(_snapshot("s2", "S2"))
            assert a2 is None and "timed out" in (err2 or "")
            assert p.is_circuit_open() is True

        # 3. Subsequent call blocked by open circuit without invoking CLI
        with patch.object(p, "_invoke_cli", new=AsyncMock()) as mock_cli:
            a3, err3 = await p.assess_candidate(_snapshot("s3", "S3"))
            assert a3 is None and "Circuit breaker" in (err3 or "")
            mock_cli.assert_not_called()

    # 4. Auth failure & quota exhaustion
    from nse_assistant.ai.antigravity_provider import AuthenticationError, QuotaExhaustedError

    p2 = AntigravityCLIProvider(AntigravityConfig(cooldown_sec=0.0, max_requests_per_session=1))
    with patch.object(p2, "is_cli_installed", return_value=True):
        with patch.object(p2, "_invoke_cli", new=AsyncMock(side_effect=AuthenticationError("auth req"))):
            _, e_auth = await p2.assess_candidate(_snapshot("s4", "S4"))
            assert "Authentication" in (e_auth or "") or "auth" in (e_auth or "")
        with patch.object(p2, "_invoke_cli", new=AsyncMock(side_effect=QuotaExhaustedError("quota"))):
            _, e_q = await p2.assess_candidate(_snapshot("s5", "S5"))
            assert "Quota" in (e_q or "") or "quota" in (e_q or "")
