"""Strategy 1 (Hypothesis): Trend Pullback."""

from datetime import timedelta

from pydantic import BaseModel

from nse_assistant.analysis.context import MarketContext, MarketRegime, StockContext
from nse_assistant.models import CandleBar
from nse_assistant.strategies.base import StrategyProposal, TradeDirection


class TrendPullbackConfig(BaseModel):
    enabled: bool = True
    adx_min: float = 20.0
    rsi_long_min: float = 40.0
    rsi_long_max: float = 58.0
    rsi_short_min: float = 42.0
    rsi_short_max: float = 60.0
    atr_sl_mult: float = 1.5
    rr_target_mult: float = 2.0
    expiry_minutes: int = 15


class TrendPullbackStrategy:
    """Pullback to EMA20 within an established trend (unvalidated hypothesis)."""

    strategy_id = "trend_pullback"
    requires_completed_candle = True
    suitable_regimes = (MarketRegime.TRENDING_BULLISH, MarketRegime.TRENDING_BEARISH)

    def __init__(self, config: TrendPullbackConfig | None = None) -> None:
        self.config = config or TrendPullbackConfig()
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
        if s5 is None or not s5.is_warmed_up or s5.atr is None or s5.ema_mid is None or s5.ema_slow is None or s5.rsi is None or s5.adx is None:
            return None
        if s5.adx < self.config.adx_min:
            return None

        atr = max(s5.atr, 0.05)
        dist_ema20 = abs(s5.close - s5.ema_mid)
        near_ema20 = dist_ema20 <= 0.75 * atr

        if not near_ema20:
            return None

        if s5.ema_mid > s5.ema_slow and self.config.rsi_long_min <= s5.rsi <= self.config.rsi_long_max:
            sl = round(s5.close - self.config.atr_sl_mult * atr, 2)
            risk = max(s5.close - sl, 0.05)
            target = round(s5.close + self.config.rr_target_mult * risk, 2)
            return StrategyProposal(
                instrument_key=stock_ctx.instrument.instrument_key,
                symbol=stock_ctx.instrument.symbol,
                strategy_id=self.strategy_id,
                direction=TradeDirection.LONG,
                detected_at_ist=s5.ts_ist,
                entry_low=round(s5.close - 0.1 * atr, 2),
                entry_high=round(s5.close + 0.1 * atr, 2),
                stop_loss=sl,
                target=target,
                gross_rr_ratio=round((target - s5.close) / risk, 2),
                invalidation_price=sl,
                invalidation_condition=f"5m close below EMA50 ({s5.ema_slow:.2f}) or SL ({sl:.2f})",
                expires_at_ist=s5.ts_ist + timedelta(minutes=self.config.expiry_minutes),
                suitable_regimes=list(self.suitable_regimes),
                supporting_indicators={
                    "rsi_5m": round(s5.rsi, 2),
                    "adx_5m": round(s5.adx, 2),
                    "ema20_5m": round(s5.ema_mid, 2),
                    "ema50_5m": round(s5.ema_slow, 2),
                    "atr_5m": round(atr, 2),
                },
                candlestick_patterns=s5.candlestick_patterns,
                explanation=(
                    f"Bullish trend pullback near 5m EMA20 ({s5.ema_mid:.2f}) with "
                    f"ADX={s5.adx:.1f} and RSI={s5.rsi:.1f}."
                ),
            )

        if s5.ema_mid < s5.ema_slow and self.config.rsi_short_min <= s5.rsi <= self.config.rsi_short_max:
            sl = round(s5.close + self.config.atr_sl_mult * atr, 2)
            risk = max(sl - s5.close, 0.05)
            target = round(s5.close - self.config.rr_target_mult * risk, 2)
            return StrategyProposal(
                instrument_key=stock_ctx.instrument.instrument_key,
                symbol=stock_ctx.instrument.symbol,
                strategy_id=self.strategy_id,
                direction=TradeDirection.SHORT,
                detected_at_ist=s5.ts_ist,
                entry_low=round(s5.close - 0.1 * atr, 2),
                entry_high=round(s5.close + 0.1 * atr, 2),
                stop_loss=sl,
                target=target,
                gross_rr_ratio=round((s5.close - target) / risk, 2),
                invalidation_price=sl,
                invalidation_condition=f"5m close above EMA50 ({s5.ema_slow:.2f}) or SL ({sl:.2f})",
                expires_at_ist=s5.ts_ist + timedelta(minutes=self.config.expiry_minutes),
                suitable_regimes=list(self.suitable_regimes),
                supporting_indicators={
                    "rsi_5m": round(s5.rsi, 2),
                    "adx_5m": round(s5.adx, 2),
                    "ema20_5m": round(s5.ema_mid, 2),
                    "ema50_5m": round(s5.ema_slow, 2),
                    "atr_5m": round(atr, 2),
                },
                candlestick_patterns=s5.candlestick_patterns,
                explanation=(
                    f"Bearish trend pullback near 5m EMA20 ({s5.ema_mid:.2f}) with "
                    f"ADX={s5.adx:.1f} and RSI={s5.rsi:.1f}."
                ),
            )
        return None
