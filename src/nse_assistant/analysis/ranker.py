"""Transparent, configurable opportunity ranking engine.

NOTE: Heuristic ranking scores are comparative priority weights, NOT statistical
probabilities of trade success.
"""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field

from nse_assistant.analysis.context import MarketContext, StockContext
from nse_assistant.strategies.base import StrategyProposal, TradeDirection


class DataFreshness(StrEnum):
    LIVE = "LIVE"
    REPLAY = "REPLAY"
    STALE = "STALE"


class RankingWeights(BaseModel):
    """Configurable linear weights for opportunity ranking (0-100 scale)."""

    rr_weight: float = 30.0
    mtf_alignment_weight: float = 25.0
    regime_match_weight: float = 25.0
    volume_confirmation_weight: float = 10.0
    pattern_confirmation_weight: float = 10.0
    min_score_threshold: float = 35.0
    min_gross_rr: float = 1.2


class OpportunityCandidate(BaseModel):
    """Structured candidate opportunity emitted by the Phase 2 pipeline."""

    symbol: str
    instrument_key: str
    strategy_id: str
    direction: TradeDirection
    detected_at_ist: datetime
    data_freshness: DataFreshness
    entry_range: tuple[float, float]
    stop_loss: float
    target: float
    gross_rr_ratio: float
    supporting_indicators: dict[str, float | str | bool] = Field(default_factory=dict)
    candlestick_patterns: dict[str, int] = Field(default_factory=dict)
    market_context: dict[str, object] = Field(default_factory=dict)
    ranking_score: float = Field(ge=0.0, le=100.0)
    explanation: str
    expires_at_ist: datetime
    invalidation_condition: str
    invalidation_price: float


class OpportunityRanker:
    """Scores and ranks StrategyProposals; returns [] when conditions are unsuitable."""

    def __init__(self, weights: RankingWeights | None = None) -> None:
        self.weights = weights or RankingWeights()

    def score_and_rank(
        self,
        proposals: list[tuple[StrategyProposal, StockContext]],
        market_ctx: MarketContext,
        freshness: DataFreshness,
    ) -> list[OpportunityCandidate]:
        """Score proposals and filter out stale feeds or low-quality setups."""
        if freshness == DataFreshness.STALE:
            return []

        candidates: list[OpportunityCandidate] = []
        w = self.weights

        for prop, sctx in proposals:
            if prop.gross_rr_ratio < w.min_gross_rr:
                continue

            rr_score = min(prop.gross_rr_ratio / 3.0, 1.0) * w.rr_weight

            mtf_score = 0.0
            if (prop.direction == TradeDirection.LONG and "BULLISH" in sctx.mtf_alignment) or (
                prop.direction == TradeDirection.SHORT and "BEARISH" in sctx.mtf_alignment
            ):
                mtf_score = w.mtf_alignment_weight if "ALIGNED" in sctx.mtf_alignment else w.mtf_alignment_weight * 0.5

            regime_score = (
                w.regime_match_weight if market_ctx.regime in prop.suitable_regimes else 0.0
            )

            vol_score = 0.0
            if sctx.snap_5m and sctx.snap_5m.relative_volume:
                vol_score = min(sctx.snap_5m.relative_volume / 2.0, 1.0) * w.volume_confirmation_weight

            pat_score = w.pattern_confirmation_weight if prop.candlestick_patterns else 0.0

            total_score = round(rr_score + mtf_score + regime_score + vol_score + pat_score, 2)
            if total_score < w.min_score_threshold:
                continue

            candidates.append(
                OpportunityCandidate(
                    symbol=prop.symbol,
                    instrument_key=prop.instrument_key,
                    strategy_id=prop.strategy_id,
                    direction=prop.direction,
                    detected_at_ist=prop.detected_at_ist,
                    data_freshness=freshness,
                    entry_range=(prop.entry_low, prop.entry_high),
                    stop_loss=prop.stop_loss,
                    target=prop.target,
                    gross_rr_ratio=prop.gross_rr_ratio,
                    supporting_indicators=prop.supporting_indicators,
                    candlestick_patterns=prop.candlestick_patterns,
                    market_context={
                        "regime": market_ctx.regime.value,
                        "nifty_verified": market_ctx.nifty_data_verified,
                        "nifty_direction": market_ctx.nifty_direction,
                        "mtf_alignment": sctx.mtf_alignment,
                        "sector": sctx.instrument.sector,
                        "sector_roc_5": sctx.sector_roc_5,
                        "relative_strength_vs_nifty": sctx.relative_strength_vs_nifty,
                    },
                    ranking_score=total_score,
                    explanation=prop.explanation,
                    expires_at_ist=prop.expires_at_ist,
                    invalidation_condition=prop.invalidation_condition,
                    invalidation_price=prop.invalidation_price,
                )
            )

        candidates.sort(key=lambda c: c.ranking_score, reverse=True)
        return candidates
