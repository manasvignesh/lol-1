"""Strategy 3 (Hypothesis): Opening Range Breakout (09:15–09:30 IST)."""

from datetime import time, timedelta

from pydantic import BaseModel

from nse_assistant.analysis.context import MarketContext, MarketRegime, StockContext
from nse_assistant.models import CandleBar
from nse_assistant.strategies.base import StrategyProposal, TradeDirection


class OpeningRangeConfig(BaseModel):
    enabled: bool = True
    orb_end_time: time = time(9, 30)
    min_rel_volume: float = 1.2
    rr_target_mult: float = 1.8
    expiry_minutes: int = 15


class OpeningRangeBreakoutStrategy:
    """15-minute Opening Range Breakout using completed 1m bars from 09:15–09:30 IST."""

    strategy_id = "opening_range_breakout"
    requires_completed_candle = True
    suitable_regimes = (
        MarketRegime.TRENDING_BULLISH,
        MarketRegime.TRENDING_BEARISH,
        MarketRegime.HIGH_VOLATILITY,
    )

    def __init__(self, config: OpeningRangeConfig | None = None) -> None:
        self.config = config or OpeningRangeConfig()
        self.enabled = self.config.enabled

    def evaluate(
        self,
        stock_ctx: StockContext,
        market_ctx: MarketContext,
        completed_bars_1m: list[CandleBar],
    ) -> StrategyProposal | None:
        if not self.enabled or not completed_bars_1m:
            return None
        s1 = stock_ctx.snap_1m
        if s1 is None or not s1.is_warmed_up or s1.atr is None:
            return None
        if s1.ts_ist.time() < self.config.orb_end_time:
            return None

        session_day = s1.ts_ist.date()
        orb_bars = [
            b
            for b in completed_bars_1m
            if b.ts_ist.date() == session_day and time(9, 15) <= b.ts_ist.time() < self.config.orb_end_time
        ]
        if len(orb_bars) < 3:
            return None

        orb_high = max(b.high for b in orb_bars)
        orb_low = min(b.low for b in orb_bars)
        orb_range = max(orb_high - orb_low, 0.05)
        atr = max(s1.atr, 0.05)
        rel_vol = s1.relative_volume or 1.0
        if rel_vol < self.config.min_rel_volume:
            return None

        if s1.close > orb_high:
            sl = round(max(orb_high - orb_range * 0.5, s1.close - 1.5 * atr), 2)
            risk = max(s1.close - sl, 0.05)
            target = round(s1.close + self.config.rr_target_mult * risk, 2)
            return StrategyProposal(
                instrument_key=stock_ctx.instrument.instrument_key,
                symbol=stock_ctx.instrument.symbol,
                strategy_id=self.strategy_id,
                direction=TradeDirection.LONG,
                detected_at_ist=s1.ts_ist,
                entry_low=round(orb_high, 2),
                entry_high=round(s1.close + 0.1 * atr, 2),
                stop_loss=sl,
                target=target,
                gross_rr_ratio=round((target - s1.close) / risk, 2),
                invalidation_price=orb_high,
                invalidation_condition=f"1m close falls below ORB high ({orb_high:.2f})",
                expires_at_ist=s1.ts_ist + timedelta(minutes=self.config.expiry_minutes),
                suitable_regimes=list(self.suitable_regimes),
                supporting_indicators={"orb_high": orb_high, "orb_low": orb_low, "rel_vol_1m": round(rel_vol, 2)},
                candlestick_patterns=s1.candlestick_patterns,
                explanation=f"1m close ({s1.close:.2f}) broke above 09:15-09:30 ORB high ({orb_high:.2f}).",
            )

        if s1.close < orb_low:
            sl = round(min(orb_low + orb_range * 0.5, s1.close + 1.5 * atr), 2)
            risk = max(sl - s1.close, 0.05)
            target = round(s1.close - self.config.rr_target_mult * risk, 2)
            return StrategyProposal(
                instrument_key=stock_ctx.instrument.instrument_key,
                symbol=stock_ctx.instrument.symbol,
                strategy_id=self.strategy_id,
                direction=TradeDirection.SHORT,
                detected_at_ist=s1.ts_ist,
                entry_low=round(s1.close - 0.1 * atr, 2),
                entry_high=round(orb_low, 2),
                stop_loss=sl,
                target=target,
                gross_rr_ratio=round((s1.close - target) / risk, 2),
                invalidation_price=orb_low,
                invalidation_condition=f"1m close reclaims ORB low ({orb_low:.2f})",
                expires_at_ist=s1.ts_ist + timedelta(minutes=self.config.expiry_minutes),
                suitable_regimes=list(self.suitable_regimes),
                supporting_indicators={"orb_high": orb_high, "orb_low": orb_low, "rel_vol_1m": round(rel_vol, 2)},
                candlestick_patterns=s1.candlestick_patterns,
                explanation=f"1m close ({s1.close:.2f}) broke below 09:15-09:30 ORB low ({orb_low:.2f}).",
            )
        return None
