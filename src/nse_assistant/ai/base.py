"""Provider-independent AI intelligence interface for future Antigravity integration.

Phase 1 intentionally implements no trading strategies or paid AI APIs.
"""

from datetime import datetime
from typing import Protocol

from pydantic import BaseModel, Field

from nse_assistant.models import CandleBar, Timeframe


class SetupCandidate(BaseModel):
    """Structured market context passed to an intelligence provider in Phase 2+."""

    instrument_key: str
    symbol: str
    ts_ist: datetime
    timeframe: Timeframe
    recent_bars: list[CandleBar]
    indicators: dict[str, float] = Field(default_factory=dict)


class AIDecision(BaseModel):
    """Advisory output from an intelligence provider (never bypasses risk rules)."""

    approved: bool
    confidence: float = Field(ge=0.0, le=1.0)
    reasoning: str
    provider_name: str


class IntelligenceProvider(Protocol):
    """Provider-independent contract for future Antigravity / local AI integration."""

    @property
    def name(self) -> str: ...

    async def evaluate_setup(self, candidate: SetupCandidate) -> AIDecision: ...


class NoOpIntelligenceProvider:
    """Phase 1 placeholder provider; performs no AI calls or strategy evaluation."""

    @property
    def name(self) -> str:
        return "noop-phase1"

    async def evaluate_setup(self, candidate: SetupCandidate) -> AIDecision:
        return AIDecision(
            approved=False,
            confidence=0.0,
            reasoning="Phase 1 monitoring mode: strategy & AI evaluation disabled.",
            provider_name=self.name,
        )
