"""Strategy 4 (Hypothesis): VWAP Mean Reversion."""

from datetime import timedelta

from pydantic import BaseModel

from nse_assistant.analysis.context import MarketContext, MarketRegime, StockContext
from nse_assistant.models import CandleBar
from nse_assistant.strategies.base import StrategyProposal, TradeDirection


class VWAPMeanReversionConfig(BaseModel):
    enabled: bool = True
    adx_max: float = 22.0
    atr_stretch_mult: float = 1.5
    rsi_oversold: float = 32.0
    rsi_overbought: float = 68.0
    atr_sl_mult: float = 1.2
    expiry_minutes: int = 15


class VWAPMeanReversionStrategy:
    """Mean reversion back toward intraday VWAP in ranging/non-trending regimes."""

    strategy_id = "vwap_mean_reversion"
    requires_completed_candle = True
    suitable_regimes = (MarketRegime.RANGING,)

    def __init__(self, config: VWAPMeanReversionConfig | None = None) -> None:
        self.config = config or VWAPMeanReversionConfig()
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
        if s5 is None or not s5.is_warmed_up or s5.vwap is None or s5.atr is None or s5.rsi is None or s5.adx is None:
            return None
        if s5.adx > self.config.adx_max:
            return None

        atr = max(s5.atr, 0.05)
        dist = s5.close - s5.vwap

        if dist <= -self.config.atr_stretch_mult * atr and s5.rsi <= self.config.rsi_oversold:
            sl = round(s5.close - self.config.atr_sl_mult * atr, 2)
            risk = max(s5.close - sl, 0.05)
            target = round(s5.vwap, 2)
            rr = round((target - s5.close) / risk, 2)
            if rr <= 0:
                return None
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
                gross_rr_ratio=rr,
                invalidation_price=sl,
                invalidation_condition=f"Trend accelerates below SL ({sl:.2f}) or ADX > {self.config.adx_max}",
                expires_at_ist=s5.ts_ist + timedelta(minutes=self.config.expiry_minutes),
                suitable_regimes=list(self.suitable_regimes),
                supporting_indicators={"vwap": round(s5.vwap, 2), "rsi_5m": round(s5.rsi, 2), "adx_5m": round(s5.adx, 2)},
                candlestick_patterns=s5.candlestick_patterns,
                explanation=f"Oversold stretch ({dist:.2f}) below VWAP ({s5.vwap:.2f}) in ranging market (ADX={s5.adx:.1f}).",
            )

        if dist >= self.config.atr_stretch_mult * atr and s5.rsi >= self.config.rsi_overbought:
            sl = round(s5.close + self.config.atr_sl_mult * atr, 2)
            risk = max(sl - s5.close, 0.05)
            target = round(s5.vwap, 2)
            rr = round((s5.close - target) / risk, 2)
            if rr <= 0:
                return None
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
                gross_rr_ratio=rr,
                invalidation_price=sl,
                invalidation_condition=f"Trend accelerates above SL ({sl:.2f}) or ADX > {self.config.adx_max}",
                expires_at_ist=s5.ts_ist + timedelta(minutes=self.config.expiry_minutes),
                suitable_regimes=list(self.suitable_regimes),
                supporting_indicators={"vwap": round(s5.vwap, 2), "rsi_5m": round(s5.rsi, 2), "adx_5m": round(s5.adx, 2)},
                candlestick_patterns=s5.candlestick_patterns,
                explanation=f"Overbought stretch (+{dist:.2f}) above VWAP ({s5.vwap:.2f}) in ranging market (ADX={s5.adx:.1f}).",
            )
        return None
