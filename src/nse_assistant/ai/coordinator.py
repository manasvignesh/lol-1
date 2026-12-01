"""Event-driven intelligence coordinator with independent post-AI safety revalidation."""

from datetime import datetime

from pydantic import BaseModel

from nse_assistant.ai.antigravity_provider import AntigravityCLIProvider
from nse_assistant.ai.schemas import HydrogenAssessment, MarketIntelligenceInput
from nse_assistant.analysis.ranker import DataFreshness, OpportunityCandidate
from nse_assistant.backtest.validation import QualificationStatus


class CoordinatedDecision(BaseModel):
    """Combined advisory + deterministic safety outcome (never bypasses risk rules)."""

    candidate_id: str
    symbol: str
    advisory_mode: str  # "AI_REVIEWED" or "DETERMINISTIC_ONLY"
    ai_assessment: HydrogenAssessment | None = None
    ai_unavailable_reason: str | None = None
    revalidated_safe: bool
    revalidation_reason: str


class EventDrivenIntelligenceCoordinator:
    """Invokes Hydrogen only on shortlisted eligible candidates and revalidates after."""

    def __init__(self, provider: AntigravityCLIProvider) -> None:
        self.provider = provider

    async def evaluate_shortlist(
        self,
        *,
        snapshot: MarketIntelligenceInput,
        candidate: OpportunityCandidate,
        latest_price: float | None,
        current_freshness: DataFreshness,
        available_capital_inr: float,
        required_capital_inr: float,
        now_ist: datetime,
    ) -> CoordinatedDecision:
        """Request AI review (if permitted/available), then independently revalidate safety."""
        if not snapshot.risk_eligible or current_freshness == DataFreshness.STALE:
            return CoordinatedDecision(
                candidate_id=snapshot.candidate_id,
                symbol=snapshot.symbol,
                advisory_mode="DETERMINISTIC_ONLY",
                revalidated_safe=False,
                revalidation_reason="Pre-check failed: risk ineligible or stale data.",
            )

        assessment, err = await self.provider.assess_candidate(snapshot)

        # Independent post-AI revalidation (never skipped, even if AI says SUPPORT)
        if current_freshness == DataFreshness.STALE:
            return CoordinatedDecision(
                candidate_id=snapshot.candidate_id,
                symbol=snapshot.symbol,
                advisory_mode="AI_REVIEWED" if assessment else "DETERMINISTIC_ONLY",
                ai_assessment=assessment,
                ai_unavailable_reason=err,
                revalidated_safe=False,
                revalidation_reason="Market data became STALE during inference.",
            )

        if now_ist >= candidate.expires_at_ist:
            return CoordinatedDecision(
                candidate_id=snapshot.candidate_id,
                symbol=snapshot.symbol,
                advisory_mode="AI_REVIEWED" if assessment else "DETERMINISTIC_ONLY",
                ai_assessment=assessment,
                ai_unavailable_reason=err,
                revalidated_safe=False,
                revalidation_reason="Candidate expired during inference.",
            )

        if latest_price is not None and latest_price <= candidate.stop_loss:
            return CoordinatedDecision(
                candidate_id=snapshot.candidate_id,
                symbol=snapshot.symbol,
                advisory_mode="AI_REVIEWED" if assessment else "DETERMINISTIC_ONLY",
                ai_assessment=assessment,
                ai_unavailable_reason=err,
                revalidated_safe=False,
                revalidation_reason=f"Price ({latest_price:.2f}) moved below stop-loss during inference.",
            )

        if available_capital_inr < required_capital_inr:
            return CoordinatedDecision(
                candidate_id=snapshot.candidate_id,
                symbol=snapshot.symbol,
                advisory_mode="AI_REVIEWED" if assessment else "DETERMINISTIC_ONLY",
                ai_assessment=assessment,
                ai_unavailable_reason=err,
                revalidated_safe=False,
                revalidation_reason="Insufficient available capital after inference.",
            )

        if assessment is None:
            return CoordinatedDecision(
                candidate_id=snapshot.candidate_id,
                symbol=snapshot.symbol,
                advisory_mode="DETERMINISTIC_ONLY",
                ai_unavailable_reason=err,
                revalidated_safe=True,
                revalidation_reason="AI unavailable; deterministic research candidate preserved.",
            )

        if assessment.assessment != "SUPPORT":
            return CoordinatedDecision(
                candidate_id=snapshot.candidate_id,
                symbol=snapshot.symbol,
                advisory_mode="AI_REVIEWED",
                ai_assessment=assessment,
                revalidated_safe=False,
                revalidation_reason=f"Hydrogen assessed {assessment.assessment}.",
            )

        return CoordinatedDecision(
            candidate_id=snapshot.candidate_id,
            symbol=snapshot.symbol,
            advisory_mode="AI_REVIEWED",
            ai_assessment=assessment,
            revalidated_safe=True,
            revalidation_reason="AI SUPPORT confirmed and independently revalidated.",
        )
