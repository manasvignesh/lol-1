"""Strategy 2 (Hypothesis): Volume-Confirmed Breakout / Breakdown."""

from datetime import timedelta

from pydantic import BaseModel

from nse_assistant.analysis.context import MarketContext, MarketRegime, StockContext
from nse_assistant.models import CandleBar
from nse_assistant.strategies.base import StrategyProposal, TradeDirection


class VolumeBreakoutConfig(BaseModel):
    enabled: bool = True
    min_rel_volume: float = 1.5
    atr_sl_mult: float = 1.2
    rr_target_mult: float = 2.0
    expiry_minutes: int = 10


class VolumeBreakoutStrategy:
    """Resistance breakout or support breakdown confirmed by relative volume spike."""

    strategy_id = "volume_breakout"
    requires_completed_candle = True
    suitable_regimes = (
        MarketRegime.TRENDING_BULLISH,
        MarketRegime.TRENDING_BEARISH,
        MarketRegime.HIGH_VOLATILITY,
    )

    def __init__(self, config: VolumeBreakoutConfig | None = None) -> None:
        self.config = config or VolumeBreakoutConfig()
        self.enabled = self.config.enabled

    def evaluate(
        self,
        stock_ctx: StockContext,
        market_ctx: MarketContext,
        completed_bars_1m: list[CandleBar],
    ) -> StrategyProposal | None:
        if not self.enabled:
            return None
        s5 = stock_ctx.snap_5m
        if s5 is None or not s5.is_warmed_up or s5.atr is None or s5.relative_volume is None:
            return None
        if s5.relative_volume < self.config.min_rel_volume:
            return None

        atr = max(s5.atr, 0.05)

        if s5.breakout_up and s5.resistance_level is not None:
            sl = round(min(s5.resistance_level - 0.5 * atr, s5.close - self.config.atr_sl_mult * atr), 2)
            risk = max(s5.close - sl, 0.05)
            target = round(s5.close + self.config.rr_target_mult * risk, 2)
            return StrategyProposal(
                instrument_key=stock_ctx.instrument.instrument_key,
                symbol=stock_ctx.instrument.symbol,
                strategy_id=self.strategy_id,
                direction=TradeDirection.LONG,
                detected_at_ist=s5.ts_ist,
                entry_low=round(s5.resistance_level, 2),
                entry_high=round(s5.close + 0.15 * atr, 2),
                stop_loss=sl,
                target=target,
                gross_rr_ratio=round((target - s5.close) / risk, 2),
                invalidation_price=s5.resistance_level,
                invalidation_condition=f"5m close falls back below breakout level {s5.resistance_level:.2f}",
                expires_at_ist=s5.ts_ist + timedelta(minutes=self.config.expiry_minutes),
                suitable_regimes=list(self.suitable_regimes),
                supporting_indicators={
                    "resistance": round(s5.resistance_level, 2),
                    "rel_volume": round(s5.relative_volume, 2),
                    "atr_5m": round(atr, 2),
                },
                candlestick_patterns=s5.candlestick_patterns,
                explanation=(
                    f"5m breakout above resistance {s5.resistance_level:.2f} with "
                    f"{s5.relative_volume:.2f}x relative volume."
                ),
            )

        if s5.breakdown_down and s5.support_level is not None:
            sl = round(max(s5.support_level + 0.5 * atr, s5.close + self.config.atr_sl_mult * atr), 2)
            risk = max(sl - s5.close, 0.05)
            target = round(s5.close - self.config.rr_target_mult * risk, 2)
            return StrategyProposal(
                instrument_key=stock_ctx.instrument.instrument_key,
                symbol=stock_ctx.instrument.symbol,
                strategy_id=self.strategy_id,
                direction=TradeDirection.SHORT,
                detected_at_ist=s5.ts_ist,
                entry_low=round(s5.close - 0.15 * atr, 2),
                entry_high=round(s5.support_level, 2),
                stop_loss=sl,
                target=target,
                gross_rr_ratio=round((s5.close - target) / risk, 2),
                invalidation_price=s5.support_level,
                invalidation_condition=f"5m close reclaims support level {s5.support_level:.2f}",
                expires_at_ist=s5.ts_ist + timedelta(minutes=self.config.expiry_minutes),
                suitable_regimes=list(self.suitable_regimes),
                supporting_indicators={
                    "support": round(s5.support_level, 2),
                    "rel_volume": round(s5.relative_volume, 2),
                    "atr_5m": round(atr, 2),
                },
                candlestick_patterns=s5.candlestick_patterns,
                explanation=(
                    f"5m breakdown below support {s5.support_level:.2f} with "
                    f"{s5.relative_volume:.2f}x relative volume."
                ),
            )
        return None
