"""Experimental comparison framework for Deterministic vs Hydrogen-assisted evaluation."""

from pydantic import BaseModel

from nse_assistant.ai.coordinator import CoordinatedDecision


class ModeEvaluationSummary(BaseModel):
    """Metrics comparing Mode A (Deterministic), Mode B (Hydrogen), Mode C (Hydrogen+History)."""

    mode_label: str
    total_candidates: int = 0
    accepted_count: int = 0
    rejected_count: int = 0
    ai_unavailable_count: int = 0
    acceptance_rate_pct: float = 0.0
    quota_consumed: int = 0


def summarize_mode(
    mode_label: str, decisions: list[CoordinatedDecision], quota_consumed: int = 0
) -> ModeEvaluationSummary:
    total = len(decisions)
    accepted = sum(1 for d in decisions if d.revalidated_safe)
    rejected = total - accepted
    unavail = sum(1 for d in decisions if d.advisory_mode == "DETERMINISTIC_ONLY")
    rate = round((accepted / total * 100.0), 2) if total > 0 else 0.0
    return ModeEvaluationSummary(
        mode_label=mode_label,
        total_candidates=total,
        accepted_count=accepted,
        rejected_count=rejected,
        ai_unavailable_count=unavail,
        acceptance_rate_pct=rate,
        quota_consumed=quota_consumed,
    )
