"""End-to-end Phase 2 analysis pipeline (TA-Lib -> Context -> Strategies -> Ranker -> Lifecycle)."""

import time
from datetime import datetime

from nse_assistant.analysis.context import MarketContext, MarketContextEngine
from nse_assistant.analysis.indicators import IndicatorConfig, TechnicalAnalyzer
from nse_assistant.analysis.lifecycle import ManagedSignal, SignalLifecycleManager
from nse_assistant.analysis.ranker import DataFreshness, OpportunityCandidate, OpportunityRanker
from nse_assistant.models import CandleBar, InstrumentInfo, Timeframe
from nse_assistant.strategies.base import Strategy, StrategyProposal
from nse_assistant.strategies.opening_range_breakout import OpeningRangeBreakoutStrategy
from nse_assistant.strategies.trend_pullback import TrendPullbackStrategy
from nse_assistant.strategies.volume_breakout import VolumeBreakoutStrategy
from nse_assistant.strategies.vwap_mean_reversion import VWAPMeanReversionStrategy


class AnalysisPipeline:
    """Coordinates incremental TA, market context, modular strategies, ranking, and FSM."""

    def __init__(
        self,
        indicator_config: IndicatorConfig | None = None,
        strategies: list[Strategy] | None = None,
        ranker: OpportunityRanker | None = None,
        lifecycle: SignalLifecycleManager | None = None,
    ) -> None:
        self.analyzer = TechnicalAnalyzer(indicator_config)
        self.context_engine = MarketContextEngine(self.analyzer)
        self.strategies: list[Strategy] = (
            strategies
            if strategies is not None
            else [
                TrendPullbackStrategy(),
                VolumeBreakoutStrategy(),
                OpeningRangeBreakoutStrategy(),
                VWAPMeanReversionStrategy(),
            ]
        )
        self.ranker = ranker or OpportunityRanker()
        self.lifecycle = lifecycle or SignalLifecycleManager()
        self.last_analysis_ms: float = 0.0
        self.last_candidates: list[OpportunityCandidate] = []
        self.last_market_context: MarketContext | None = None

    def preload_history(self, bars: list[CandleBar]) -> None:
        """Warm up indicator buffers using historical completed bars."""
        self.analyzer.preload_bars(bars)

    def process_completed_bars(
        self,
        completed_bars: list[CandleBar],
        instruments: list[InstrumentInfo],
        freshness: DataFreshness,
        now_ist: datetime,
    ) -> list[ManagedSignal]:
        """Update indicators for newly completed bars and evaluate all 50 stocks."""
        t0 = time.perf_counter()

        # Never trigger confirmed signals on stale or incomplete data
        valid_bars = [b for b in completed_bars if b.is_complete]
        for bar in valid_bars:
            self.analyzer.update(bar)

        latest_prices: dict[str, float] = {}
        for inst in instruments:
            s1 = self.analyzer.get_snapshot(inst.instrument_key, Timeframe.M1)
            if s1 is not None:
                latest_prices[inst.instrument_key] = s1.close

        self.lifecycle.update_market_state(latest_prices, now_ist, freshness)

        if freshness == DataFreshness.STALE or not valid_bars:
            self.last_candidates = []
            self.last_analysis_ms = (time.perf_counter() - t0) * 1000.0
            return []

        market_ctx = self.context_engine.build_market_context(instruments)
        self.last_market_context = market_ctx

        proposals_with_ctx: list[tuple[StrategyProposal, object]] = []
        for inst in instruments:
            sctx = self.context_engine.build_stock_context(inst, market_ctx)
            bars_1m = self.analyzer.get_bars(inst.instrument_key, Timeframe.M1)
            for strat in self.strategies:
                if not strat.enabled:
                    continue
                prop = strat.evaluate(sctx, market_ctx, bars_1m)
                if prop is not None:
                    proposals_with_ctx.append((prop, sctx))

        ranked = self.ranker.score_and_rank(proposals_with_ctx, market_ctx, freshness)  # type: ignore[arg-type]
        self.last_candidates = ranked
        newly_promoted = self.lifecycle.submit_candidates(ranked, now_ist)

        self.last_analysis_ms = (time.perf_counter() - t0) * 1000.0
        return newly_promoted
