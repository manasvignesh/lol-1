"""Structured input & output schemas and factual-consistency validation for Hydrogen."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from nse_assistant.analysis.ranker import DataFreshness
from nse_assistant.backtest.validation import QualificationStatus


class CompactCandle(BaseModel):
    ts_ist: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int


class MarketIntelligenceInput(BaseModel):
    """Compact, sanitized market snapshot sent to Hydrogen (zero credentials/PII)."""

    snapshot_id: str
    candidate_id: str
    symbol: str
    instrument_key: str
    market_timestamp_ist: datetime
    data_freshness: DataFreshness
    recent_completed_candles_5m: list[CompactCandle] = Field(default_factory=list)
    indicators: dict[str, float | str | bool] = Field(default_factory=dict)
    candlestick_patterns: dict[str, int] = Field(default_factory=dict)
    support_level: float | None = None
    resistance_level: float | None = None
    relative_volume: float | None = None
    mtf_alignment: str = "NEUTRAL"
    nifty_direction: str = "UNAVAILABLE"
    sector: str = "UNKNOWN"
    sector_roc_5: float | None = None
    strategy_id: str
    strategy_qualification: QualificationStatus
    entry_range: tuple[float, float]
    stop_loss: float
    target: float
    estimated_charges_inr: float
    net_rr_ratio: float
    risk_eligible: bool
    historical_stats: dict[str, float | int | str] | None = None
    shortlisted_peers: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)


class HydrogenAssessment(BaseModel):
    """Strict structured response contract from Hydrogen."""

    candidate_id: str
    snapshot_id: str
    assessed_at_ist: datetime
    assessment: Literal["SUPPORT", "REJECT", "INSUFFICIENT_EVIDENCE"]
    relative_rank: int = Field(ge=1)
    supporting_evidence: list[str] = Field(default_factory=list)
    contradictory_evidence: list[str] = Field(default_factory=list)
    identified_risks: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    referenced_values: dict[str, float | int | str | bool | list[float]] = Field(
        default_factory=dict
    )
    explanation: str = Field(min_length=5, max_length=2000)


def validate_assessment_facts(
    resp: HydrogenAssessment, snapshot: MarketIntelligenceInput
) -> tuple[bool, str]:
    """Verify IDs match and any referenced numeric values exist in the original snapshot."""
    if resp.candidate_id != snapshot.candidate_id:
        return False, f"Mismatched candidate_id: {resp.candidate_id} != {snapshot.candidate_id}"
    if resp.snapshot_id != snapshot.snapshot_id:
        return False, f"Mismatched snapshot_id: {resp.snapshot_id} != {snapshot.snapshot_id}"

    allowed_numbers: list[float] = [
        snapshot.entry_range[0],
        snapshot.entry_range[1],
        snapshot.stop_loss,
        snapshot.target,
        snapshot.estimated_charges_inr,
        snapshot.net_rr_ratio,
    ]
    if snapshot.support_level is not None:
        allowed_numbers.append(snapshot.support_level)
    if snapshot.resistance_level is not None:
        allowed_numbers.append(snapshot.resistance_level)
    if snapshot.relative_volume is not None:
        allowed_numbers.append(snapshot.relative_volume)
    if snapshot.sector_roc_5 is not None:
        allowed_numbers.append(snapshot.sector_roc_5)
    if snapshot.historical_stats:
        for v in snapshot.historical_stats.values():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                allowed_numbers.append(float(v))
    for v in snapshot.indicators.values():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            allowed_numbers.append(float(v))
    for c in snapshot.recent_completed_candles_5m:
        allowed_numbers.extend([c.open, c.high, c.low, c.close, float(c.volume)])

    for key, ref_val in resp.referenced_values.items():
        if not isinstance(ref_val, (int, float)) or isinstance(ref_val, bool):
            continue
        if not any(abs(float(ref_val) - a) <= max(0.05, abs(a) * 0.01) for a in allowed_numbers):
            return False, f"Unsupported/hallucinated value for '{key}': {ref_val}"

    return True, "OK"
