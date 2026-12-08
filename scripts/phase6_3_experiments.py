"""Phase 6.3 Strategy Research & Edge Discovery Experiment Runner (Zero Look-Ahead, Full NSE Friction)."""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path

from nse_assistant.analysis.context import MarketContext, MarketContextEngine, MarketRegime, StockContext
from nse_assistant.analysis.indicators import TechnicalAnalyzer
from nse_assistant.analysis.lifecycle import SignalLifecycleManager
from nse_assistant.analysis.ranker import DataFreshness, OpportunityCandidate, OpportunityRanker, RankingWeights
from nse_assistant.backtest.costs import NSECostModel
from nse_assistant.backtest.simulator import (
    BacktestConfig,
    BacktestResult,
    EventDrivenBacktester,
    ExitReason,
    TradeRecord,
    _OpenPosition,
)
from nse_assistant.backtest.validation import compute_metrics, qualify_strategy
from nse_assistant.models import CandleBar, InstrumentInfo, Timeframe
from nse_assistant.strategies.base import StrategyProposal, TradeDirection
from scripts.phase6_2_revalidate import (
    DB_PATH,
    _compute_split_dates,
    _load_bars_for_date_range,
    _load_universe_and_sector_map,
)

OUT_DIR = Path("reports/phase6_3/experiments")


class _BaseResearchStrategy:
    """Base helper tracking strictly past intraday state (never using future bars)."""

    strategy_id: str = "research_base"
    enabled: bool = True
    requires_completed_candle: bool = True
    suitable_regimes: tuple[MarketRegime, ...] = tuple(MarketRegime)

    def __init__(self) -> None:
        self._trades_today_by_key: dict[tuple[str, date], int] = defaultdict(int)
        self._last_signal_ts: dict[str, datetime] = {}

    def _can_emit(self, key: str, ts: datetime, cooldown_mins: int = 30, max_per_day: int = 1) -> bool:
        d = ts.date()
        if self._trades_today_by_key[(key, d)] >= max_per_day:
            return False
        prev = self._last_signal_ts.get(key)
        if prev is not None and (ts - prev).total_seconds() < cooldown_mins * 60:
            return False
        return True

    def _mark_emitted(self, key: str, ts: datetime) -> None:
        self._trades_today_by_key[(key, ts.date())] += 1
        self._last_signal_ts[key] = ts

    def _make_prop(
        self,
        sctx: StockContext,
        ts: datetime,
        entry_px: float,
        sl: float,
        tgt: float,
        min_tgt_pct: float,
        expiry_mins: int,
        expl: str,
        direction: TradeDirection = TradeDirection.LONG,
    ) -> StrategyProposal | None:
        if entry_px <= 0:
            return None
        tgt_pct = abs(tgt - entry_px) / entry_px * 100.0
        if tgt_pct < min_tgt_pct:
            return None
        if direction == TradeDirection.LONG:
            risk = entry_px - sl
            reward = tgt - entry_px
        else:
            risk = sl - entry_px
            reward = entry_px - tgt
        if risk <= 0.05 or reward <= 0.05:
            return None
        rr = round(reward / risk, 2)
        if rr < 1.3:
            return None
        key = sctx.instrument.instrument_key
        self._mark_emitted(key, ts)
        s5 = sctx.snap_5m
        return StrategyProposal(
            instrument_key=key,
            symbol=sctx.instrument.symbol,
            strategy_id=self.strategy_id,
            direction=direction,
            detected_at_ist=ts,
            entry_low=round(entry_px * 0.999, 2),
            entry_high=round(entry_px * 1.001, 2),
            stop_loss=round(sl, 2),
            target=round(tgt, 2),
            gross_rr_ratio=rr,
            invalidation_price=round(sl, 2),
            invalidation_condition=f"Stop {sl:.2f}",
            expires_at_ist=ts + timedelta(minutes=expiry_mins),
            suitable_regimes=list(self.suitable_regimes),
            supporting_indicators={"tgt_pct": round(tgt_pct, 3)},
            candlestick_patterns=s5.candlestick_patterns if s5 else {},
            explanation=expl,
        )


class E01TrendPullbackStrict15m(_BaseResearchStrategy):
    """Regime + Nifty + 15m/MTF aligned pullback with >=1.0% target hurdle and 1 trade/stock/day."""

    strategy_id = "E01_trend_pullback_strict_15m"
    suitable_regimes = (MarketRegime.TRENDING_BULLISH,)

    def evaluate(self, sctx: StockContext, mctx: MarketContext, bars_1m: list[CandleBar]) -> StrategyProposal | None:
        s5, s15 = sctx.snap_5m, sctx.snap_15m
        if not s5 or not s15 or not s5.is_warmed_up or not s15.is_warmed_up:
            return None
        if not (time(9, 45) <= s5.ts_ist.time() <= time(13, 30)):
            return None
        if mctx.regime != MarketRegime.TRENDING_BULLISH or mctx.nifty_direction != "BULLISH":
            return None
        if sctx.mtf_alignment != "BULLISH_ALIGNED":
            return None
        if not s5.atr or not s15.atr or not s5.ema_mid or not s5.rsi or not s15.ema_mid or not s15.ema_slow:
            return None
        if s15.ema_mid <= s15.ema_slow or abs(s5.close - s5.ema_mid) > 0.75 * s5.atr:
            return None
        if not (42.0 <= s5.rsi <= 58.0):
            return None
        if not self._can_emit(sctx.instrument.instrument_key, s5.ts_ist):
            return None
        sl = s5.close - 1.5 * s15.atr
        tgt = s5.close + 2.5 * (s5.close - sl)
        return self._make_prop(sctx, s5.ts_ist, s5.close, sl, tgt, 1.0, 15, "E01 15m-aligned bullish pullback")


class E02VolumeBreakoutStrict15m(_BaseResearchStrategy):
    """15m breakout confirmed by >=2.0x 15m vol, Nifty bullish, RS>0.25%, >=1.0% target."""

    strategy_id = "E02_volume_breakout_strict_15m"
    suitable_regimes = (MarketRegime.TRENDING_BULLISH, MarketRegime.HIGH_VOLATILITY)

    def evaluate(self, sctx: StockContext, mctx: MarketContext, bars_1m: list[CandleBar]) -> StrategyProposal | None:
        s15 = sctx.snap_15m
        if not s15 or not s15.is_warmed_up or not s15.atr or not s15.relative_volume:
            return None
        if not (time(9, 45) <= s15.ts_ist.time() <= time(13, 30)):
            return None
        if mctx.nifty_direction != "BULLISH":
            return None
        if (sctx.relative_strength_vs_nifty or 0.0) < 0.25:
            return None
        if not s15.breakout_up or s15.relative_volume < 2.0:
            return None
        if not self._can_emit(sctx.instrument.instrument_key, s15.ts_ist):
            return None
        sl = s15.close - 1.5 * s15.atr
        tgt = s15.close + 2.0 * (s15.close - sl)
        return self._make_prop(sctx, s15.ts_ist, s15.close, sl, tgt, 1.0, 20, "E02 15m high-vol RS breakout")


class E03WideOrb30Regime(_BaseResearchStrategy):
    """30m opening range (09:15-09:45) breakout evaluated on 5m bar with Nifty bullish & >=1.2% tgt."""

    strategy_id = "E03_wide_orb30_regime"
    suitable_regimes = (MarketRegime.TRENDING_BULLISH,)

    def __init__(self) -> None:
        super().__init__()
        self._orb_ranges: dict[tuple[str, date], tuple[float, float]] = {}

    def evaluate(self, sctx: StockContext, mctx: MarketContext, bars_1m: list[CandleBar]) -> StrategyProposal | None:
        s5, s15 = sctx.snap_5m, sctx.snap_15m
        if not s5 or not s15 or not s5.is_warmed_up or not s15.atr:
            return None
        t = s5.ts_ist
        if t.time() < time(9, 45) or t.time() > time(12, 0):
            return None
        if mctx.nifty_direction != "BULLISH" or sctx.mtf_alignment != "BULLISH_ALIGNED":
            return None
        key_day = (sctx.instrument.instrument_key, t.date())
        if key_day not in self._orb_ranges and bars_1m:
            orb_b = [b for b in bars_1m if b.ts_ist.date() == t.date() and time(9, 15) <= b.ts_ist.time() < time(9, 45)]
            if len(orb_b) >= 15:
                self._orb_ranges[key_day] = (max(b.high for b in orb_b), min(b.low for b in orb_b))
        rng = self._orb_ranges.get(key_day)
        if rng is None:
            return None
        orb_hi, orb_lo = rng
        orb_pct = (orb_hi - orb_lo) / orb_lo * 100.0 if orb_lo > 0 else 0.0
        if orb_pct < 0.45 or s5.close <= orb_hi or (s5.relative_volume or 0.0) < 1.3:
            return None
        if not self._can_emit(sctx.instrument.instrument_key, t):
            return None
        sl = max(orb_lo, s5.close - 1.5 * s15.atr)
        tgt = s5.close + 2.0 * (s5.close - sl)
        return self._make_prop(sctx, t, s5.close, sl, tgt, 1.2, 20, "E03 30m wide ORB regime-filtered")


class E04VwapMrReversalConfirmed(_BaseResearchStrategy):
    """Deep VWAP oversold stretch with 1m/5m reversal confirmation & >=0.9% reversion target."""

    strategy_id = "E04_vwap_mr_reversal_confirmed"
    suitable_regimes = (MarketRegime.RANGING, MarketRegime.TRENDING_BULLISH)

    def evaluate(self, sctx: StockContext, mctx: MarketContext, bars_1m: list[CandleBar]) -> StrategyProposal | None:
        s5, s15 = sctx.snap_5m, sctx.snap_15m
        if not s5 or not s15 or not s5.is_warmed_up or not s5.vwap or not s5.atr or not s5.rsi or not s5.adx:
            return None
        if not (time(10, 0) <= s5.ts_ist.time() <= time(13, 30)):
            return None
        if mctx.regime == MarketRegime.TRENDING_BEARISH or mctx.nifty_direction == "BEARISH":
            return None
        if s5.adx > 25.0 or s5.rsi > 30.0:
            return None
        if (s5.close - s5.vwap) > -1.8 * s5.atr:
            return None
        # Reversal confirmation: latest 1m candle closes green above prev close
        if len(bars_1m) < 2 or bars_1m[-1].close <= bars_1m[-1].open or bars_1m[-1].close <= bars_1m[-2].close:
            return None
        if not self._can_emit(sctx.instrument.instrument_key, s5.ts_ist):
            return None
        sl = s5.close - 1.5 * (s15.atr or s5.atr)
        tgt = s5.vwap
        return self._make_prop(sctx, s5.ts_ist, s5.close, sl, tgt, 0.9, 15, "E04 VWAP MR reversal confirmed")


class E05RsLeaderMomentum15m(_BaseResearchStrategy):
    """Institutional RS leader continuation: RS>=0.40, sector>0, 15m ADX>=22, wide 2/3 ATR."""

    strategy_id = "E05_rs_leader_momentum_15m"
    suitable_regimes = (MarketRegime.TRENDING_BULLISH,)

    def evaluate(self, sctx: StockContext, mctx: MarketContext, bars_1m: list[CandleBar]) -> StrategyProposal | None:
        s15 = sctx.snap_15m
        if not s15 or not s15.is_warmed_up or not s15.atr or not s15.adx:
            return None
        if not (time(10, 0) <= s15.ts_ist.time() <= time(13, 30)):
            return None
        if mctx.nifty_direction != "BULLISH" or sctx.mtf_alignment != "BULLISH_ALIGNED":
            return None
        if (sctx.relative_strength_vs_nifty or 0.0) < 0.40 or (sctx.sector_roc_5 or 0.0) <= 0.15:
            return None
        if s15.adx < 22.0 or s15.vwap is None or s15.close <= s15.vwap:
            return None
        if not self._can_emit(sctx.instrument.instrument_key, s15.ts_ist):
            return None
        sl = s15.close - 2.0 * s15.atr
        tgt = s15.close + 3.0 * s15.atr
        return self._make_prop(sctx, s15.ts_ist, s15.close, sl, tgt, 1.0, 20, "E05 RS leader 15m momentum")


class E06BbSqueezeBreakout15m(_BaseResearchStrategy):
    """15m Bollinger Band squeeze breakout with volume >=1.8x and Nifty bullish."""

    strategy_id = "E06_bb_squeeze_breakout_15m"
    suitable_regimes = (MarketRegime.TRENDING_BULLISH, MarketRegime.RANGING)

    def evaluate(self, sctx: StockContext, mctx: MarketContext, bars_1m: list[CandleBar]) -> StrategyProposal | None:
        s15 = sctx.snap_15m
        if not s15 or not s15.is_warmed_up or not s15.bb_width_pct or not s15.bb_upper or not s15.atr or not s15.relative_volume:
            return None
        if not (time(10, 0) <= s15.ts_ist.time() <= time(13, 30)):
            return None
        if mctx.nifty_direction != "BULLISH":
            return None
        if s15.bb_width_pct > 1.2 or s15.close <= s15.bb_upper or s15.relative_volume < 1.8:
            return None
        if not self._can_emit(sctx.instrument.instrument_key, s15.ts_ist):
            return None
        sl = s15.close - 1.5 * s15.atr
        tgt = s15.close + 2.5 * (s15.close - sl)
        return self._make_prop(sctx, s15.ts_ist, s15.close, sl, tgt, 1.0, 20, "E06 15m BB squeeze breakout")


class E07VwapPullbackLeader(_BaseResearchStrategy):
    """Intraday leader pulling back to rising VWAP (within 0.4 ATR) in bullish Nifty regime."""

    strategy_id = "E07_vwap_pullback_leader"
    suitable_regimes = (MarketRegime.TRENDING_BULLISH,)

    def evaluate(self, sctx: StockContext, mctx: MarketContext, bars_1m: list[CandleBar]) -> StrategyProposal | None:
        s5, s15 = sctx.snap_5m, sctx.snap_15m
        if not s5 or not s15 or not s5.is_warmed_up or not s5.vwap or not s5.atr or not s15.atr:
            return None
        if not (time(10, 15) <= s5.ts_ist.time() <= time(13, 15)):
            return None
        if mctx.nifty_direction != "BULLISH" or s15.trend_direction != "BULLISH":
            return None
        if (sctx.relative_strength_vs_nifty or 0.0) < 0.2:
            return None
        if not (0 <= (s5.close - s5.vwap) <= 0.4 * s5.atr):
            return None
        if s5.rsi is None or not (45.0 <= s5.rsi <= 62.0):
            return None
        if not self._can_emit(sctx.instrument.instrument_key, s5.ts_ist):
            return None
        sl = s5.vwap - 1.2 * s15.atr
        tgt = s5.close + 2.5 * (s5.close - sl)
        return self._make_prop(sctx, s5.ts_ist, s5.close, sl, tgt, 1.0, 15, "E07 Rising VWAP pullback in bull leader")


class E08LowTurnoverSingleHold(_BaseResearchStrategy):
    """Low-turnover mid-morning single-entry leader (10:30-11:30), wide 2.0% SL / 3.0% TGT to EOD."""

    strategy_id = "E08_low_turnover_single_hold"
    suitable_regimes = (MarketRegime.TRENDING_BULLISH,)

    def evaluate(self, sctx: StockContext, mctx: MarketContext, bars_1m: list[CandleBar]) -> StrategyProposal | None:
        s15 = sctx.snap_15m
        if not s15 or not s15.is_warmed_up or not s15.vwap:
            return None
        if not (time(10, 30) <= s15.ts_ist.time() <= time(11, 30)):
            return None
        if mctx.nifty_direction != "BULLISH" or sctx.mtf_alignment != "BULLISH_ALIGNED":
            return None
        if (sctx.relative_strength_vs_nifty or 0.0) < 0.50 or s15.close <= s15.vwap:
            return None
        if not self._can_emit(sctx.instrument.instrument_key, s15.ts_ist):
            return None
        sl = s15.close * 0.98
        tgt = s15.close * 1.03
        return self._make_prop(sctx, s15.ts_ist, s15.close, sl, tgt, 1.5, 30, "E08 Single daily RS leader hold to EOD")


class E10RsiDipInBullTrend15m(_BaseResearchStrategy):
    """Oversold 5m dip (RSI<=35 + green 1m turn) inside strong 15m uptrend (EMA20>EMA50, ADX>=20)."""

    strategy_id = "E10_rsi_dip_in_bull_trend_15m"
    suitable_regimes = (MarketRegime.TRENDING_BULLISH, MarketRegime.RANGING)

    def evaluate(self, sctx: StockContext, mctx: MarketContext, bars_1m: list[CandleBar]) -> StrategyProposal | None:
        s5, s15 = sctx.snap_5m, sctx.snap_15m
        if not s5 or not s15 or not s5.is_warmed_up or not s15.is_warmed_up or not s5.rsi or not s15.atr or not s15.adx:
            return None
        if not (time(10, 0) <= s5.ts_ist.time() <= time(13, 45)):
            return None
        if mctx.regime == MarketRegime.TRENDING_BEARISH:
            return None
        if not (s15.ema_mid and s15.ema_slow and s15.ema_mid > s15.ema_slow and s15.adx >= 20.0):
            return None
        if s5.rsi > 35.0:
            return None
        if len(bars_1m) < 2 or bars_1m[-1].close <= bars_1m[-1].open:
            return None
        if not self._can_emit(sctx.instrument.instrument_key, s5.ts_ist):
            return None
        sl = s5.close - 1.5 * s15.atr
        tgt = s5.close + 2.2 * (s5.close - sl)
        return self._make_prop(sctx, s5.ts_ist, s5.close, sl, tgt, 1.0, 15, "E10 5m oversold dip in 15m uptrend")


class E11AfternoonLeaderContinuation(_BaseResearchStrategy):
    """Afternoon trend continuation (13:00-14:00 IST) on strong Nifty bullish & RS>=0.35."""

    strategy_id = "E11_afternoon_leader_continuation"
    suitable_regimes = (MarketRegime.TRENDING_BULLISH,)

    def evaluate(self, sctx: StockContext, mctx: MarketContext, bars_1m: list[CandleBar]) -> StrategyProposal | None:
        s15 = sctx.snap_15m
        if not s15 or not s15.is_warmed_up or not s15.atr or not s15.vwap:
            return None
        if not (time(13, 0) <= s15.ts_ist.time() <= time(14, 0)):
            return None
        if mctx.nifty_direction != "BULLISH" or sctx.mtf_alignment != "BULLISH_ALIGNED":
            return None
        if (sctx.relative_strength_vs_nifty or 0.0) < 0.35 or s15.close <= s15.vwap or (s15.relative_volume or 0.0) < 1.3:
            return None
        if not self._can_emit(sctx.instrument.instrument_key, s15.ts_ist):
            return None
        sl = s15.close - 1.5 * s15.atr
        tgt = s15.close + 2.2 * (s15.close - sl)
        return self._make_prop(sctx, s15.ts_ist, s15.close, sl, tgt, 0.9, 15, "E11 Afternoon RS leader continuation")


RESEARCH_FACTORIES = {
    "E01_trend_pullback_strict_15m": E01TrendPullbackStrict15m,
    "E02_volume_breakout_strict_15m": E02VolumeBreakoutStrict15m,
    "E03_wide_orb30_regime": E03WideOrb30Regime,
    "E04_vwap_mr_reversal_confirmed": E04VwapMrReversalConfirmed,
    "E05_rs_leader_momentum_15m": E05RsLeaderMomentum15m,
    "E06_bb_squeeze_breakout_15m": E06BbSqueezeBreakout15m,
    "E07_vwap_pullback_leader": E07VwapPullbackLeader,
    "E08_low_turnover_single_hold": E08LowTurnoverSingleHold,
    "E10_rsi_dip_in_bull_trend_15m": E10RsiDipInBullTrend15m,
    "E11_afternoon_leader_continuation": E11AfternoonLeaderContinuation,
}


@dataclass
class _ExpPortfolioState:
    key: str
    strategy: object
    ranker: OpportunityRanker
    lifecycle: SignalLifecycleManager
    available_capital: float
    open_positions: dict[str, _OpenPosition] = field(default_factory=dict)
    pending_entries: list[OpportunityCandidate] = field(default_factory=list)
    trades: list[TradeRecord] = field(default_factory=list)
    equity_curve: list[tuple[datetime, float]] = field(default_factory=list)
    trade_seq: int = 0
    signals_generated: int = 0
    skipped_capital: int = 0


def run_experiments_on_split(
    split_name: str,
    bars: list[CandleBar],
    instruments: list[InstrumentInfo],
    sector_map: dict[str, str],
    keys: list[str],
    cfg: BacktestConfig,
    label_suffix: str = "",
) -> dict[str, dict]:
    """Run multiple research candidates over one split sharing TA calculation cleanly."""
    bt_helper = EventDrivenBacktester(cfg)
    sizer = bt_helper.sizer
    analyzer = TechnicalAnalyzer()
    context_engine = MarketContextEngine(analyzer)

    # Note: min_score_threshold=35.0, min_gross_rr=1.2 (same frozen OpportunityRanker weights!)
    states = [
        _ExpPortfolioState(
            key=k,
            strategy=RESEARCH_FACTORIES[k](),
            ranker=OpportunityRanker(),
            lifecycle=SignalLifecycleManager(),
            available_capital=cfg.initial_capital,
        )
        for k in keys
    ]

    dedup_map: dict[tuple[str, Timeframe, datetime], CandleBar] = {}
    for b in bars:
        if b.is_complete:
            dedup_map[(b.instrument_key, b.timeframe, b.ts_ist)] = b

    exec_by_open: dict[datetime, dict[str, CandleBar]] = defaultdict(dict)
    completed_by_ts: dict[datetime, list[CandleBar]] = defaultdict(list)
    completed_exec_by_ts: dict[datetime, dict[str, CandleBar]] = defaultdict(dict)

    for b in dedup_map.values():
        comp_ts = b.completed_at_ist
        completed_by_ts[comp_ts].append(b)
        if b.timeframe == Timeframe.M1:
            exec_by_open[b.ts_ist][b.instrument_key] = b
            completed_exec_by_ts[comp_ts][b.instrument_key] = b

    ordered_timestamps = sorted(set(exec_by_open.keys()) | set(completed_by_ts.keys()))
    last_bar_by_key: dict[str, CandleBar] = {}

    for step_idx, ts in enumerate(ordered_timestamps):
        finished_exec = completed_exec_by_ts.get(ts, {})
        if finished_exec:
            last_bar_by_key.update(finished_exec)
        for st in states:
            for key in list(st.open_positions.keys()):
                bar = finished_exec.get(key)
                if bar is None:
                    continue
                pos = st.open_positions[key]
                exit_info = bt_helper._check_exit(pos, bar)
                if exit_info is None:
                    continue
                raw_exit_px, reason = exit_info
                st.trade_seq += 1
                rec, _ = bt_helper._close_position(pos, ts, raw_exit_px, reason)
                st.trades.append(rec)
                st.available_capital = round(st.available_capital + pos.capital_allocated + rec.costs.net_pnl, 2)
                st.open_positions.pop(key, None)

        step_completed = completed_by_ts.get(ts, [])
        if step_completed:
            step_sorted = sorted(step_completed, key=lambda b: (b.timeframe.minutes, b.instrument_key, b.ts_ist))
            for bar in step_sorted:
                analyzer.update(bar)

            latest_prices: dict[str, float] = {}
            for inst in instruments:
                s1 = analyzer.get_snapshot(inst.instrument_key, Timeframe.M1)
                if s1 is not None:
                    latest_prices[inst.instrument_key] = s1.close

            market_ctx = context_engine.build_market_context(instruments)
            sctx_by_key = {
                inst.instrument_key: context_engine.build_stock_context(inst, market_ctx)
                for inst in instruments
            }
            bars1m_by_key = {
                inst.instrument_key: analyzer.get_bars(inst.instrument_key, Timeframe.M1)
                for inst in instruments
            }

            for st in states:
                st.lifecycle.update_market_state(latest_prices, ts, DataFreshness.REPLAY)
                proposals_with_ctx = []
                for inst in instruments:
                    sctx = sctx_by_key[inst.instrument_key]
                    prop = st.strategy.evaluate(sctx, market_ctx, bars1m_by_key[inst.instrument_key])  # type: ignore[attr-defined]
                    if prop is not None:
                        proposals_with_ctx.append((prop, sctx))
                ranked = st.ranker.score_and_rank(proposals_with_ctx, market_ctx, DataFreshness.REPLAY)
                newly_qualified = st.lifecycle.submit_candidates(ranked, ts)
                for sig in newly_qualified:
                    st.signals_generated += 1
                    st.pending_entries.append(sig.candidate)

        open_exec = exec_by_open.get(ts, {})
        for st in states:
            if st.pending_entries and open_exec:
                remaining_pending: list[OpportunityCandidate] = []
                for cand in st.pending_entries:
                    if cfg.long_only and cand.direction != TradeDirection.LONG:
                        continue
                    if cand.instrument_key in st.open_positions:
                        continue
                    if ts >= cand.expires_at_ist or ts.time() >= cfg.eod_square_off_time:
                        continue
                    if len(st.open_positions) >= cfg.max_simultaneous_positions:
                        st.skipped_capital += 1
                        continue
                    bar = open_exec.get(cand.instrument_key)
                    if bar is None:
                        remaining_pending.append(cand)
                        continue

                    base_entry = bt_helper._compute_delayed_open(bar)
                    current_equity = st.available_capital + sum(p.capital_allocated for p in st.open_positions.values())
                    risk_budget = round(current_equity * (cfg.risk_per_trade_pct / 100.0), 2)
                    sizing = sizer.calculate_size(
                        trade_date=ts.date(),
                        available_capital_inr=st.available_capital,
                        risk_budget_inr=risk_budget,
                        entry_price=base_entry,
                        stop_loss=cand.stop_loss,
                        target=cand.target,
                    )
                    if not sizing.approved or sizing.qty <= 0:
                        st.skipped_capital += 1
                        continue
                    alloc = sizing.capital_required_inr
                    if alloc > st.available_capital:
                        st.skipped_capital += 1
                        continue

                    st.available_capital = round(st.available_capital - alloc, 2)
                    entry_slip_total = round(base_entry * (cfg.slippage_pct / 100.0) * sizing.qty, 4)
                    entry_spread_total = round(base_entry * (cfg.half_spread_pct / 100.0) * sizing.qty, 4)
                    st.open_positions[cand.instrument_key] = _OpenPosition(
                        trade_id=st.trade_seq + len(st.open_positions) + 1,
                        candidate=cand,
                        qty=sizing.qty,
                        entry_price=sizing.effective_entry_price,
                        entry_ts_ist=ts,
                        entry_slippage_inr=entry_slip_total,
                        entry_spread_inr=entry_spread_total,
                        capital_allocated=alloc,
                        planned_risk_inr=sizing.planned_risk_inr,
                        risk_budget_inr=risk_budget,
                    )
                st.pending_entries = remaining_pending

            total_equity = st.available_capital + sum(p.capital_allocated for p in st.open_positions.values())
            st.equity_curve.append((ts, round(total_equity, 2)))

        if (step_idx + 1) % 10000 == 0:
            print(f"  [EXP:{split_name}{label_suffix}] {step_idx+1}/{len(ordered_timestamps)} steps", flush=True)

    out: dict[str, dict] = {}
    for st in states:
        for key, pos in list(st.open_positions.items()):
            last_b = last_bar_by_key.get(key)
            if last_b is not None:
                st.trade_seq += 1
                rec, _ = bt_helper._close_position(pos, last_b.completed_at_ist, last_b.close, ExitReason.END_OF_DATA)
                st.trades.append(rec)
                st.available_capital = round(st.available_capital + pos.capital_allocated + rec.costs.net_pnl, 2)
        st.open_positions.clear()

        res = BacktestResult(
            config=cfg,
            trades=st.trades,
            equity_curve=st.equity_curve,
            final_capital=round(st.available_capital, 2),
            signals_generated=st.signals_generated,
            signals_skipped_capital=st.skipped_capital,
            data_label=f"{split_name}{label_suffix}",
        )
        metrics = compute_metrics(res, sector_map=sector_map, bootstrap_samples=500, seed=42)
        monthly = metrics.monthly_returns_inr
        wf_ratio = round(sum(1 for p in monthly.values() if p > 0) / len(monthly), 4) if monthly else 0.0
        status, reason = qualify_strategy(metrics, has_real_historical_data=True, walk_forward_positive_ratio=wf_ratio)

        # Concentration / sensitivity checks
        stock_pnls = list(metrics.stock_wise_net_pnl.values())
        best_stock_pnl = max(stock_pnls) if stock_pnls else 0.0
        leave_best_stock = round(metrics.net_pnl_inr - best_stock_pnl, 2)
        sorted_pnls = sorted((t.costs.net_pnl for t in st.trades), reverse=True)
        top_k = max(1, int(len(sorted_pnls) * 0.05)) if sorted_pnls else 0
        leave_top5_trades = round(metrics.net_pnl_inr - sum(sorted_pnls[:top_k]), 2) if sorted_pnls else 0.0
        pos_stocks_pct = round(sum(1 for p in stock_pnls if p > 0) / len(stock_pnls) * 100.0, 1) if stock_pnls else 0.0

        exp_id = f"{st.key}{label_suffix}"
        out[exp_id] = {
            "experiment_id": exp_id,
            "base_hypothesis": st.key,
            "split": split_name,
            "cost_multiplier": cfg.cost_multiplier,
            "slippage_pct": cfg.slippage_pct,
            "half_spread_pct": cfg.half_spread_pct,
            "qualification": status.value,
            "qualification_reason": reason,
            "walk_forward_positive_ratio": wf_ratio,
            "leave_best_stock_out_net_inr": leave_best_stock,
            "leave_top5pct_trades_out_net_inr": leave_top5_trades,
            "positive_stocks_pct": pos_stocks_pct,
            "signals_generated": res.signals_generated,
            "signals_skipped_capital": res.signals_skipped_capital,
            "metrics": metrics.model_dump(),
        }
        print(
            f"[{split_name.upper()}{label_suffix}] {exp_id:38s} | n={metrics.total_trades:4d} | "
            f"gross={metrics.gross_pnl_inr:9.2f} | net={metrics.net_pnl_inr:9.2f} | "
            f"PF={metrics.profit_factor:.3f} | DD={metrics.max_drawdown_pct:5.2f}% | "
            f"CI={metrics.bootstrap_ci_95_inr} | viol={metrics.risk_budget_violations} | {status.value}",
            flush=True,
        )
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["train", "validation", "holdout"], required=True)
    parser.add_argument("--keys", nargs="*", default=list(RESEARCH_FACTORIES.keys()))
    parser.add_argument("--zero-cost-diag", action="store_true")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    instruments, sector_map = _load_universe_and_sector_map()
    train_d, val_d, hold_d = _compute_split_dates(DB_PATH)
    date_map = {"train": train_d, "validation": val_d, "holdout": hold_d}
    d_slice = date_map[args.split]
    print(f"[EXP] Loading {args.split.upper()} {d_slice[0]}..{d_slice[-1]} ({len(d_slice)} days)...", flush=True)
    bars = _load_bars_for_date_range(DB_PATH, d_slice[0], d_slice[-1])

    cfg_real = BacktestConfig(
        initial_capital=100_000.0,
        risk_per_trade_pct=1.0,
        max_simultaneous_positions=3,
        reaction_delay_sec=5,
        slippage_pct=0.05,
        half_spread_pct=0.025,
        cost_multiplier=1.0,
        long_only=True,
    )
    results = run_experiments_on_split(args.split, bars, instruments, sector_map, args.keys, cfg_real)

    if args.zero_cost_diag:
        # Note BacktestConfig requires cost_multiplier > 0, so use 1e-6 for frictionless raw-alpha diagnostic
        cfg_zero = BacktestConfig(
            initial_capital=100_000.0,
            risk_per_trade_pct=1.0,
            max_simultaneous_positions=3,
            reaction_delay_sec=0,
            slippage_pct=0.0,
            half_spread_pct=0.0,
            cost_multiplier=1e-6,
            long_only=True,
        )
        z_res = run_experiments_on_split(
            args.split, bars, instruments, sector_map, ["E01_trend_pullback_strict_15m", "E05_rs_leader_momentum_15m", "E08_low_turnover_single_hold", "E10_rsi_dip_in_bull_trend_15m"], cfg_zero, label_suffix="__ZERO_COST_DIAG"
        )
        results.update(z_res)

    out_path = OUT_DIR / f"experiments_{args.split}.json"
    out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"[SAVED] {out_path}", flush=True)


if __name__ == "__main__":
    main()
