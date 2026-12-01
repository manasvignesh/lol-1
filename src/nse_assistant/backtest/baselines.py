"""Simple baseline strategies for fair comparison against the 4 hypotheses."""

from datetime import time, timedelta

from nse_assistant.analysis.context import MarketContext, MarketRegime, StockContext
from nse_assistant.models import CandleBar
from nse_assistant.strategies.base import StrategyProposal, TradeDirection


class NoTradeBaselineStrategy:
    """Zero-trade baseline (0 gross P&L, 0 charges, 0 drawdown)."""

    strategy_id = "baseline_no_trade"
    enabled = True
    requires_completed_candle = True
    suitable_regimes = tuple(MarketRegime)

    def evaluate(
        self,
        stock_ctx: StockContext,
        market_ctx: MarketContext,
        completed_bars_1m: list[CandleBar],
    ) -> StrategyProposal | None:
        return None


class EMACrossoverBaselineStrategy:
    """Simple 9/20 EMA bullish crossover baseline on completed 5m bars."""

    strategy_id = "baseline_ema_crossover"
    enabled = True
    requires_completed_candle = True
    suitable_regimes = (MarketRegime.TRENDING_BULLISH, MarketRegime.RANGING)

    def evaluate(
        self,
        stock_ctx: StockContext,
        market_ctx: MarketContext,
        completed_bars_1m: list[CandleBar],
    ) -> StrategyProposal | None:
        s5 = stock_ctx.snap_5m
        if s5 is None or not s5.is_warmed_up or s5.ema_fast is None or s5.ema_mid is None or s5.atr is None:
            return None
        if s5.ema_fast <= s5.ema_mid:
            return None

        atr = max(s5.atr, 0.05)
        sl = round(s5.close - 1.5 * atr, 2)
        risk = max(s5.close - sl, 0.05)
        target = round(s5.close + 2.0 * risk, 2)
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
            invalidation_condition=f"5m close below SL ({sl:.2f})",
            expires_at_ist=s5.ts_ist + timedelta(minutes=15),
            suitable_regimes=list(self.suitable_regimes),
            explanation=f"Baseline EMA9 ({s5.ema_fast:.2f}) > EMA20 ({s5.ema_mid:.2f}).",
        )


class OpeningMomentumBaselineStrategy:
    """Simple baseline: enter long after 09:30 IST if close > session open."""

    strategy_id = "baseline_opening_momentum"
    enabled = True
    requires_completed_candle = True
    suitable_regimes = tuple(MarketRegime)

    def evaluate(
        self,
        stock_ctx: StockContext,
        market_ctx: MarketContext,
        completed_bars_1m: list[CandleBar],
    ) -> StrategyProposal | None:
        s5 = stock_ctx.snap_5m
        if s5 is None or not s5.is_warmed_up or s5.atr is None or not completed_bars_1m:
            return None
        if s5.ts_ist.time() < time(9, 30):
            return None
        day_bars = [b for b in completed_bars_1m if b.ts_ist.date() == s5.ts_ist.date()]
        if not day_bars or s5.close <= day_bars[0].open:
            return None

        atr = max(s5.atr, 0.05)
        sl = round(s5.close - 1.5 * atr, 2)
        risk = max(s5.close - sl, 0.05)
        target = round(s5.close + 1.5 * risk, 2)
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
            invalidation_condition=f"Close below SL ({sl:.2f})",
            expires_at_ist=s5.ts_ist + timedelta(minutes=15),
            suitable_regimes=list(self.suitable_regimes),
            explanation="Baseline opening momentum: price > session open after 09:30 IST.",
        )
