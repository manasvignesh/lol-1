"""Market context engine: Nifty 50 regime, sector strength, relative strength, and MTF alignment."""

from enum import StrEnum

from pydantic import BaseModel, Field

from nse_assistant.analysis.indicators import IndicatorSnapshot, TechnicalAnalyzer
from nse_assistant.models import InstrumentInfo, Timeframe

NIFTY50_INDEX_KEY = "NSE_INDEX|Nifty 50"


class MarketRegime(StrEnum):
    """Market regime classification."""

    TRENDING_BULLISH = "TRENDING_BULLISH"
    TRENDING_BEARISH = "TRENDING_BEARISH"
    RANGING = "RANGING"
    HIGH_VOLATILITY = "HIGH_VOLATILITY"
    UNKNOWN = "UNKNOWN"


class MarketContext(BaseModel):
    """Market-wide, sector-level, and multi-timeframe context."""

    nifty_data_verified: bool = False
    nifty_direction: str = "UNAVAILABLE"
    nifty_roc_5: float | None = None
    regime: MarketRegime = MarketRegime.UNKNOWN
    sector_strength: dict[str, float] = Field(default_factory=dict)


class StockContext(BaseModel):
    """Per-stock multi-timeframe and relative strength context."""

    instrument: InstrumentInfo
    snap_1m: IndicatorSnapshot | None = None
    snap_5m: IndicatorSnapshot | None = None
    snap_15m: IndicatorSnapshot | None = None
    mtf_alignment: str = "NEUTRAL"
    relative_strength_vs_nifty: float | None = None
    sector_roc_5: float | None = None


def classify_regime(snap: IndicatorSnapshot | None) -> MarketRegime:
    """Classify market regime from 5m or 15m IndicatorSnapshot."""
    if snap is None or not snap.is_warmed_up:
        return MarketRegime.UNKNOWN
    if snap.volatility_state == "HIGH":
        return MarketRegime.HIGH_VOLATILITY
    if snap.adx is not None and snap.adx >= 22.0:
        if snap.trend_direction == "BULLISH":
            return MarketRegime.TRENDING_BULLISH
        if snap.trend_direction == "BEARISH":
            return MarketRegime.TRENDING_BEARISH
    if snap.adx is not None and snap.adx < 20.0:
        return MarketRegime.RANGING
    if snap.trend_direction == "BULLISH":
        return MarketRegime.TRENDING_BULLISH
    if snap.trend_direction == "BEARISH":
        return MarketRegime.TRENDING_BEARISH
    return MarketRegime.RANGING


class MarketContextEngine:
    """Aggregates Nifty 50 index, sector returns, relative strength, and MTF alignment."""

    def __init__(self, analyzer: TechnicalAnalyzer) -> None:
        self.analyzer = analyzer

    def build_market_context(self, instruments: list[InstrumentInfo]) -> MarketContext:
        """Compute global Nifty 50 & sector context; explicitly marks unavailable index data."""
        nifty_snap = self.analyzer.get_snapshot(NIFTY50_INDEX_KEY, Timeframe.M5)
        if nifty_snap is not None and nifty_snap.is_warmed_up:
            nifty_verified = True
            nifty_dir = nifty_snap.trend_direction
            nifty_roc = nifty_snap.roc_5
            regime = classify_regime(nifty_snap)
        else:
            nifty_verified = False
            nifty_dir = "UNAVAILABLE"
            nifty_roc = None
            # Infer regime from universe median only if index is unavailable
            regime = self._infer_universe_regime(instruments)

        sector_buckets: dict[str, list[float]] = {}
        for inst in instruments:
            snap = self.analyzer.get_snapshot(inst.instrument_key, Timeframe.M5)
            if snap is not None and snap.roc_5 is not None:
                sector_buckets.setdefault(inst.sector, []).append(snap.roc_5)

        sector_strength = {
            sec: round(sum(vals) / len(vals), 4)
            for sec, vals in sector_buckets.items()
            if vals
        }
        return MarketContext(
            nifty_data_verified=nifty_verified,
            nifty_direction=nifty_dir,
            nifty_roc_5=nifty_roc,
            regime=regime,
            sector_strength=sector_strength,
        )

    def _infer_universe_regime(self, instruments: list[InstrumentInfo]) -> MarketRegime:
        regimes: list[MarketRegime] = []
        for inst in instruments:
            snap = self.analyzer.get_snapshot(inst.instrument_key, Timeframe.M5)
            r = classify_regime(snap)
            if r != MarketRegime.UNKNOWN:
                regimes.append(r)
        if not regimes:
            return MarketRegime.UNKNOWN
        return max(set(regimes), key=regimes.count)

    def build_stock_context(
        self, instrument: InstrumentInfo, market_ctx: MarketContext
    ) -> StockContext:
        """Build 1m/5m/15m MTF alignment and relative strength for one stock."""
        s1 = self.analyzer.get_snapshot(instrument.instrument_key, Timeframe.M1)
        s5 = self.analyzer.get_snapshot(instrument.instrument_key, Timeframe.M5)
        s15 = self.analyzer.get_snapshot(instrument.instrument_key, Timeframe.M15)

        dirs = [s.trend_direction for s in (s1, s5, s15) if s is not None and s.is_warmed_up]
        if dirs and all(d == "BULLISH" for d in dirs):
            mtf = "BULLISH_ALIGNED"
        elif dirs and all(d == "BEARISH" for d in dirs):
            mtf = "BEARISH_ALIGNED"
        elif s5 is not None and s5.trend_direction != "NEUTRAL":
            mtf = f"MIXED_{s5.trend_direction}"
        else:
            mtf = "NEUTRAL"

        rs = None
        if market_ctx.nifty_data_verified and market_ctx.nifty_roc_5 is not None and s5 and s5.roc_5 is not None:
            rs = round(s5.roc_5 - market_ctx.nifty_roc_5, 4)

        return StockContext(
            instrument=instrument,
            snap_1m=s1,
            snap_5m=s5,
            snap_15m=s15,
            mtf_alignment=mtf,
            relative_strength_vs_nifty=rs,
            sector_roc_5=market_ctx.sector_strength.get(instrument.sector),
        )
