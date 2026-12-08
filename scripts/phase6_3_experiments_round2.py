"""Phase 6.3 Round-2 Discovery on TRAIN: Zero-cost pure-alpha diagnostics + two-sided MIS + orthogonal hypotheses."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path

from nse_assistant.analysis.context import MarketContext, MarketContextEngine, MarketRegime, StockContext
from nse_assistant.analysis.indicators import TechnicalAnalyzer
from nse_assistant.analysis.lifecycle import SignalLifecycleManager
from nse_assistant.analysis.ranker import DataFreshness, OpportunityCandidate, OpportunityRanker
from nse_assistant.backtest.costs import NSECostModel
from nse_assistant.backtest.simulator import BacktestConfig, BacktestResult, ExitReason, TradeRecord
from nse_assistant.backtest.validation import compute_metrics, qualify_strategy
from nse_assistant.models import CandleBar, InstrumentInfo, Timeframe
from nse_assistant.strategies.base import StrategyProposal, TradeDirection
from nse_assistant.strategies.opening_range_breakout import OpeningRangeBreakoutStrategy
from nse_assistant.strategies.trend_pullback import TrendPullbackStrategy
from nse_assistant.strategies.volume_breakout import VolumeBreakoutStrategy
from nse_assistant.strategies.vwap_mean_reversion import VWAPMeanReversionStrategy
from scripts.phase6_2_revalidate import (
    DB_PATH,
    _compute_split_dates,
    _load_bars_for_date_range,
    _load_universe_and_sector_map,
)
from scripts.phase6_3_experiments import (
    E01TrendPullbackStrict15m,
    E04VwapMrReversalConfirmed,
    E05RsLeaderMomentum15m,
    E08LowTurnoverSingleHold,
    _BaseResearchStrategy,
)

OUT_PATH = Path("reports/phase6_3/experiments/experiments_train_round2.json")


class E13MisTwoSidedMomentum(_BaseResearchStrategy):
    """Symmetric intraday MIS momentum: Long RS leaders on bullish Nifty; Short RS laggards on bearish Nifty."""

    strategy_id = "E13_two_sided_mis_momentum"
    suitable_regimes = (MarketRegime.TRENDING_BULLISH, MarketRegime.TRENDING_BEARISH)

    def evaluate(self, sctx: StockContext, mctx: MarketContext, bars_1m: list[CandleBar]) -> StrategyProposal | None:
        s15 = sctx.snap_15m
        if not s15 or not s15.is_warmed_up or not s15.atr or not s15.adx or not s15.vwap:
            return None
        if not (time(10, 0) <= s15.ts_ist.time() <= time(13, 30)):
            return None
        rs = sctx.relative_strength_vs_nifty
        if rs is None or s15.adx < 20.0:
            return None
        if not self._can_emit(sctx.instrument.instrument_key, s15.ts_ist, cooldown_mins=45, max_per_day=1):
            return None

        if (
            mctx.nifty_direction == "BULLISH"
            and sctx.mtf_alignment == "BULLISH_ALIGNED"
            and rs >= 0.35
            and s15.close > s15.vwap
        ):
            sl = s15.close - 2.0 * s15.atr
            tgt = s15.close + 3.0 * s15.atr
            return self._make_prop(sctx, s15.ts_ist, s15.close, sl, tgt, 1.0, 20, "E13 MIS Long RS leader", TradeDirection.LONG)

        if (
            mctx.nifty_direction == "BEARISH"
            and sctx.mtf_alignment == "BEARISH_ALIGNED"
            and rs <= -0.35
            and s15.close < s15.vwap
        ):
            sl = s15.close + 2.0 * s15.atr
            tgt = s15.close - 3.0 * s15.atr
            return self._make_prop(sctx, s15.ts_ist, s15.close, sl, tgt, 1.0, 20, "E13 MIS Short RS laggard", TradeDirection.SHORT)
        return None


class E14MisTwoSidedVwapFade(_BaseResearchStrategy):
    """Symmetric VWAP exhaustion reversal in RANGING regime with 1m turn confirmation."""

    strategy_id = "E14_two_sided_mis_vwap_fade"
    suitable_regimes = (MarketRegime.RANGING,)

    def evaluate(self, sctx: StockContext, mctx: MarketContext, bars_1m: list[CandleBar]) -> StrategyProposal | None:
        s5, s15 = sctx.snap_5m, sctx.snap_15m
        if not s5 or not s15 or not s5.is_warmed_up or not s5.vwap or not s5.atr or not s5.rsi or not s5.adx:
            return None
        if not (time(10, 0) <= s5.ts_ist.time() <= time(13, 45)) or len(bars_1m) < 2:
            return None
        if mctx.regime != MarketRegime.RANGING or s5.adx > 22.0:
            return None
        if not self._can_emit(sctx.instrument.instrument_key, s5.ts_ist, cooldown_mins=45, max_per_day=1):
            return None

        atr15 = s15.atr or s5.atr
        dist = s5.close - s5.vwap
        last1, prev1 = bars_1m[-1], bars_1m[-2]
        if dist <= -1.8 * s5.atr and s5.rsi <= 30.0 and last1.close > last1.open and last1.close > prev1.close:
            sl = s5.close - 1.5 * atr15
            return self._make_prop(sctx, s5.ts_ist, s5.close, sl, s5.vwap, 0.9, 15, "E14 MIS Long VWAP fade", TradeDirection.LONG)
        if dist >= 1.8 * s5.atr and s5.rsi >= 70.0 and last1.close < last1.open and last1.close < prev1.close:
            sl = s5.close + 1.5 * atr15
            return self._make_prop(sctx, s5.ts_ist, s5.close, sl, s5.vwap, 0.9, 15, "E14 MIS Short VWAP fade", TradeDirection.SHORT)
        return None


class E15OversoldMorningRebound(_BaseResearchStrategy):
    """Long-only oversold intraday rebound: down >=1.2% from day open + 15m RSI<35 + bullish 1m reclaim."""

    strategy_id = "E15_oversold_morning_rebound"
    suitable_regimes = (MarketRegime.RANGING, MarketRegime.TRENDING_BULLISH)

    def __init__(self) -> None:
        super().__init__()
        self._day_open: dict[tuple[str, date], float] = {}

    def evaluate(self, sctx: StockContext, mctx: MarketContext, bars_1m: list[CandleBar]) -> StrategyProposal | None:
        s5, s15 = sctx.snap_5m, sctx.snap_15m
        if not s5 or not s15 or not s5.is_warmed_up or not s15.atr or not s15.rsi or not s5.vwap:
            return None
        t = s5.ts_ist
        kday = (sctx.instrument.instrument_key, t.date())
        if kday not in self._day_open and bars_1m:
            day_b = [b for b in bars_1m if b.ts_ist.date() == t.date()]
            if day_b:
                self._day_open[kday] = day_b[0].open
        day_o = self._day_open.get(kday)
        if not day_o or not (time(10, 0) <= t.time() <= time(13, 0)):
            return None
        if mctx.nifty_direction == "BEARISH" or s15.rsi > 35.0:
            return None
        drop_pct = (s5.close - day_o) / day_o * 100.0
        if drop_pct > -1.2 or len(bars_1m) < 2:
            return None
        if bars_1m[-1].close <= bars_1m[-1].open:
            return None
        if not self._can_emit(sctx.instrument.instrument_key, t, cooldown_mins=60, max_per_day=1):
            return None
        sl = s5.close * 0.985
        tgt = max(s5.vwap, s5.close * 1.02)
        return self._make_prop(sctx, t, s5.close, sl, tgt, 1.0, 20, "E15 Oversold morning rebound", TradeDirection.LONG)


class E16MultiHourBreakoutEod(_BaseResearchStrategy):
    """Low-frequency 15m 20-bar resistance breakout in bullish regime with wide 1.8% stop & 3.0% target."""

    strategy_id = "E16_multi_hour_breakout_eod"
    suitable_regimes = (MarketRegime.TRENDING_BULLISH,)

    def evaluate(self, sctx: StockContext, mctx: MarketContext, bars_1m: list[CandleBar]) -> StrategyProposal | None:
        s15 = sctx.snap_15m
        if not s15 or not s15.is_warmed_up or not s15.ema_mid or not s15.ema_slow or not s15.relative_volume:
            return None
        if not (time(10, 0) <= s15.ts_ist.time() <= time(13, 30)):
            return None
        if mctx.nifty_direction != "BULLISH" or s15.ema_mid <= s15.ema_slow:
            return None
        if not s15.breakout_up or s15.relative_volume < 1.8 or (sctx.relative_strength_vs_nifty or 0.0) < 0.25:
            return None
        if not self._can_emit(sctx.instrument.instrument_key, s15.ts_ist, cooldown_mins=90, max_per_day=1):
            return None
        sl = s15.close * 0.982
        tgt = s15.close * 1.030
        return self._make_prop(sctx, s15.ts_ist, s15.close, sl, tgt, 1.5, 25, "E16 15m 20-bar breakout wide hold", TradeDirection.LONG)


@dataclass
class _SimOpen:
    trade_id: int
    cand: OpportunityCandidate
    qty: int
    entry_price: float
    entry_ts: datetime
    entry_slip: float
    entry_spread: float
    cap_alloc: float
    planned_risk: float
    risk_budget: float


@dataclass
class _RunnerState:
    name: str
    strategy: object
    cost_model: NSECostModel
    slippage_pct: float
    half_spread_pct: float
    delay_sec: int
    long_only: bool
    ranker: OpportunityRanker = field(default_factory=OpportunityRanker)
    lifecycle: SignalLifecycleManager = field(default_factory=SignalLifecycleManager)
    avail_cap: float = 100_000.0
    open_pos: dict[str, _SimOpen] = field(default_factory=dict)
    pending: list[OpportunityCandidate] = field(default_factory=list)
    trades: list[TradeRecord] = field(default_factory=list)
    equity_curve: list[tuple[datetime, float]] = field(default_factory=list)
    seq: int = 0
    sigs: int = 0
    skipped: int = 0


def _size_two_sided(
    cost_model: NSECostModel,
    trade_date: date,
    avail_cap: float,
    risk_budget: float,
    base_entry: float,
    sl: float,
    slip_pct: float,
    half_spr_pct: float,
    direction: TradeDirection,
) -> tuple[int, float, float, float]:
    """Symmetric cash/MIS sizing returning (qty, eff_entry, cap_needed, planned_risk)."""
    if base_entry <= 0 or avail_cap < base_entry or risk_budget <= 0:
        return 0, 0.0, 0.0, 0.0
    f_mult = (slip_pct + half_spr_pct) / 100.0
    if direction == TradeDirection.LONG:
        eff_entry = round(base_entry * (1.0 + f_mult), 2)
        if eff_entry <= sl:
            return 0, 0.0, 0.0, 0.0
        rps = max(eff_entry - sl, 0.05)
    else:
        eff_entry = round(max(0.05, base_entry * (1.0 - f_mult)), 2)
        if sl <= eff_entry:
            return 0, 0.0, 0.0, 0.0
        rps = max(sl - eff_entry, 0.05)

    qty = min(int(avail_cap // eff_entry), int(risk_budget // rps))
    while qty > 0:
        if direction == TradeDirection.LONG:
            est_exit = max(0.05, round(sl * (1.0 - f_mult), 2))
            buy_px, sell_px = eff_entry, est_exit
        else:
            est_exit = round(sl * (1.0 + f_mult), 2)
            # Short round-trip: entry is SELL leg, exit is BUY leg
            buy_px, sell_px = est_exit, eff_entry
        bd = cost_model.calculate_round_trip(
            trade_date=trade_date,
            qty=qty,
            entry_price=buy_px,
            exit_price=sell_px,
            friction_included_in_prices=True,
        )
        planned_loss = abs(min(0.0, bd.net_pnl))
        cap_req = round(qty * eff_entry, 2)
        entry_fee = bd.buy_brokerage + bd.stamp_duty if direction == TradeDirection.LONG else bd.sell_brokerage
        if planned_loss <= risk_budget and (cap_req + entry_fee) <= avail_cap:
            return qty, eff_entry, cap_req, planned_loss
        qty -= 1
    return 0, 0.0, 0.0, 0.0


def _check_exit_dir(pos: _SimOpen, bar: CandleBar) -> tuple[float, ExitReason] | None:
    sl, tgt = pos.cand.stop_loss, pos.cand.target
    if pos.cand.direction == TradeDirection.LONG:
        if bar.open <= sl:
            return bar.open, ExitReason.STOP_LOSS_GAP
        hit_sl, hit_tgt = bar.low <= sl, bar.high >= tgt
    else:
        if bar.open >= sl:
            return bar.open, ExitReason.STOP_LOSS_GAP
        hit_sl, hit_tgt = bar.high >= sl, bar.low <= tgt
    if hit_sl and hit_tgt:
        return sl, ExitReason.STOP_LOSS_AMBIGUOUS
    if hit_sl:
        return sl, ExitReason.STOP_LOSS
    if hit_tgt:
        return tgt, ExitReason.TARGET
    if bar.ts_ist.time() >= time(15, 20):
        return bar.close, ExitReason.EOD_CLOSE
    return None


def _close_dir(st: _RunnerState, pos: _SimOpen, exit_ts: datetime, raw_exit: float, reason: ExitReason) -> TradeRecord:
    e_slip = raw_exit * (st.slippage_pct / 100.0)
    e_spr = raw_exit * (st.half_spread_pct / 100.0)
    if pos.cand.direction == TradeDirection.LONG:
        fill_exit = round(max(0.05, raw_exit - e_slip - e_spr), 2)
        buy_px, sell_px = pos.entry_price, fill_exit
    else:
        fill_exit = round(raw_exit + e_slip + e_spr, 2)
        buy_px, sell_px = fill_exit, pos.entry_price

    costs = st.cost_model.calculate_round_trip(
        trade_date=exit_ts.date(),
        qty=pos.qty,
        entry_price=buy_px,
        exit_price=sell_px,
        entry_slippage_inr=pos.entry_slip,
        exit_slippage_inr=e_slip * pos.qty,
        spread_cost_inr=pos.entry_spread + (e_spr * pos.qty),
        friction_included_in_prices=True,
    )
    return TradeRecord(
        trade_id=pos.trade_id,
        symbol=pos.cand.symbol,
        instrument_key=pos.cand.instrument_key,
        strategy_id=pos.cand.strategy_id,
        direction=pos.cand.direction,
        signal_ts_ist=pos.cand.detected_at_ist,
        entry_ts_ist=pos.entry_ts,
        exit_ts_ist=exit_ts,
        reaction_delay_sec=st.delay_sec,
        qty=pos.qty,
        entry_price=pos.entry_price,
        exit_price=fill_exit,
        stop_loss=pos.cand.stop_loss,
        target=pos.cand.target,
        exit_reason=reason,
        capital_allocated=pos.cap_alloc,
        planned_risk_inr=pos.planned_risk,
        risk_budget_inr=pos.risk_budget,
        costs=costs,
    )


def main() -> None:
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    instruments, sector_map = _load_universe_and_sector_map()
    train_d, _, _ = _compute_split_dates(DB_PATH)
    print(f"[ROUND2] Loading TRAIN {train_d[0]}..{train_d[-1]} ({len(train_d)} days)...", flush=True)
    bars = _load_bars_for_date_range(DB_PATH, train_d[0], train_d[-1])

    zero_cost = NSECostModel(cost_multiplier=1e-6)
    real_cost = NSECostModel(cost_multiplier=1.0)

    runners = [
        # Zero-cost raw alpha diagnostics
        _RunnerState("E12Z_trend_pullback_zero_cost", TrendPullbackStrategy(), zero_cost, 0.0, 0.0, 0, True),
        _RunnerState("E12Z_volume_breakout_zero_cost", VolumeBreakoutStrategy(), zero_cost, 0.0, 0.0, 0, True),
        _RunnerState("E12Z_orb_zero_cost", OpeningRangeBreakoutStrategy(), zero_cost, 0.0, 0.0, 0, True),
        _RunnerState("E12Z_vwap_mr_zero_cost", VWAPMeanReversionStrategy(), zero_cost, 0.0, 0.0, 0, True),
        _RunnerState("E12Z_E01_strict_zero_cost", E01TrendPullbackStrict15m(), zero_cost, 0.0, 0.0, 0, True),
        _RunnerState("E12Z_E04_vwap_rev_zero_cost", E04VwapMrReversalConfirmed(), zero_cost, 0.0, 0.0, 0, True),
        _RunnerState("E12Z_E05_rs_leader_zero_cost", E05RsLeaderMomentum15m(), zero_cost, 0.0, 0.0, 0, True),
        _RunnerState("E12Z_E08_single_hold_zero_cost", E08LowTurnoverSingleHold(), zero_cost, 0.0, 0.0, 0, True),
        # New real-cost Round-2 hypotheses (MIS two-sided + orthogonal long-only)
        _RunnerState("E13_two_sided_mis_momentum", E13MisTwoSidedMomentum(), real_cost, 0.05, 0.025, 5, False),
        _RunnerState("E14_two_sided_mis_vwap_fade", E14MisTwoSidedVwapFade(), real_cost, 0.05, 0.025, 5, False),
        _RunnerState("E15_oversold_morning_rebound", E15OversoldMorningRebound(), real_cost, 0.05, 0.025, 5, True),
        _RunnerState("E16_multi_hour_breakout_eod", E16MultiHourBreakoutEod(), real_cost, 0.05, 0.025, 5, True),
    ]

    analyzer = TechnicalAnalyzer()
    context_engine = MarketContextEngine(analyzer)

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

    ordered_ts = sorted(set(exec_by_open.keys()) | set(completed_by_ts.keys()))
    last_bar_by_key: dict[str, CandleBar] = {}

    for idx, ts in enumerate(ordered_ts):
        fin_exec = completed_exec_by_ts.get(ts, {})
        if fin_exec:
            last_bar_by_key.update(fin_exec)
        for st in runners:
            for key in list(st.open_pos.keys()):
                bar = fin_exec.get(key)
                if bar is None:
                    continue
                pos = st.open_pos[key]
                ex = _check_exit_dir(pos, bar)
                if ex is None:
                    continue
                st.seq += 1
                rec = _close_dir(st, pos, ts, ex[0], ex[1])
                st.trades.append(rec)
                st.avail_cap = round(st.avail_cap + pos.cap_alloc + rec.costs.net_pnl, 2)
                st.open_pos.pop(key, None)

        step_comp = completed_by_ts.get(ts, [])
        if step_comp:
            step_sorted = sorted(step_comp, key=lambda b: (b.timeframe.minutes, b.instrument_key, b.ts_ist))
            for b in step_sorted:
                analyzer.update(b)
            latest_px = {
                inst.instrument_key: snap.close
                for inst in instruments
                if (snap := analyzer.get_snapshot(inst.instrument_key, Timeframe.M1)) is not None
            }
            mctx = context_engine.build_market_context(instruments)
            sctx_map = {inst.instrument_key: context_engine.build_stock_context(inst, mctx) for inst in instruments}
            b1m_map = {inst.instrument_key: analyzer.get_bars(inst.instrument_key, Timeframe.M1) for inst in instruments}
            for st in runners:
                st.lifecycle.update_market_state(latest_px, ts, DataFreshness.REPLAY)
                props = []
                for inst in instruments:
                    sctx = sctx_map[inst.instrument_key]
                    p = st.strategy.evaluate(sctx, mctx, b1m_map[inst.instrument_key])  # type: ignore[attr-defined]
                    if p is not None:
                        props.append((p, sctx))
                ranked = st.ranker.score_and_rank(props, mctx, DataFreshness.REPLAY)
                for sig in st.lifecycle.submit_candidates(ranked, ts):
                    st.sigs += 1
                    st.pending.append(sig.candidate)

        open_exec = exec_by_open.get(ts, {})
        for st in runners:
            if st.pending and open_exec:
                rem = []
                for cand in st.pending:
                    if st.long_only and cand.direction != TradeDirection.LONG:
                        continue
                    if cand.instrument_key in st.open_pos or ts >= cand.expires_at_ist or ts.time() >= time(15, 20):
                        continue
                    if len(st.open_pos) >= 3:
                        st.skipped += 1
                        continue
                    bar = open_exec.get(cand.instrument_key)
                    if bar is None:
                        rem.append(cand)
                        continue
                    delay_frac = min(st.delay_sec / 60.0, 1.0)
                    if cand.direction == TradeDirection.LONG:
                        base_entry = round(bar.open + max(0.0, bar.high - bar.open) * 0.5 * delay_frac, 2)
                    else:
                        base_entry = round(max(0.05, bar.open - max(0.0, bar.open - bar.low) * 0.5 * delay_frac), 2)
                    eq = st.avail_cap + sum(p.cap_alloc for p in st.open_pos.values())
                    rb = round(eq * 0.01, 2)
                    qty, eff_entry, cap_req, pl_risk = _size_two_sided(
                        st.cost_model, ts.date(), st.avail_cap, rb, base_entry, cand.stop_loss,
                        st.slippage_pct, st.half_spread_pct, cand.direction
                    )
                    if qty <= 0 or cap_req > st.avail_cap:
                        st.skipped += 1
                        continue
                    st.avail_cap = round(st.avail_cap - cap_req, 2)
                    st.open_pos[cand.instrument_key] = _SimOpen(
                        trade_id=st.seq + len(st.open_pos) + 1,
                        cand=cand,
                        qty=qty,
                        entry_price=eff_entry,
                        entry_ts=ts,
                        entry_slip=round(base_entry * (st.slippage_pct / 100.0) * qty, 4),
                        entry_spread=round(base_entry * (st.half_spread_pct / 100.0) * qty, 4),
                        cap_alloc=cap_req,
                        planned_risk=pl_risk,
                        risk_budget=rb,
                    )
                st.pending = rem
            eq = st.avail_cap + sum(p.cap_alloc for p in st.open_pos.values())
            st.equity_curve.append((ts, round(eq, 2)))

        if (idx + 1) % 10000 == 0:
            print(f"  [ROUND2:train] {idx+1}/{len(ordered_ts)} steps", flush=True)

    summary = {}
    for st in runners:
        for key, pos in list(st.open_pos.items()):
            lb = last_bar_by_key.get(key)
            if lb is not None:
                st.seq += 1
                rec = _close_dir(st, pos, lb.completed_at_ist, lb.close, ExitReason.END_OF_DATA)
                st.trades.append(rec)
                st.avail_cap = round(st.avail_cap + pos.cap_alloc + rec.costs.net_pnl, 2)
        st.open_pos.clear()
        res = BacktestResult(
            config=BacktestConfig(
                long_only=st.long_only,
                slippage_pct=st.slippage_pct,
                half_spread_pct=st.half_spread_pct,
                reaction_delay_sec=st.delay_sec,
                cost_multiplier=st.cost_model.cost_multiplier,
            ),
            trades=st.trades,
            equity_curve=st.equity_curve,
            final_capital=round(st.avail_cap, 2),
            signals_generated=st.sigs,
            signals_skipped_capital=st.skipped,
            data_label="TRAIN_ROUND2",
        )
        m = compute_metrics(res, sector_map=sector_map, bootstrap_samples=500, seed=42)
        wf = round(sum(1 for p in m.monthly_returns_inr.values() if p > 0) / len(m.monthly_returns_inr), 4) if m.monthly_returns_inr else 0.0
        qual, reason = qualify_strategy(m, has_real_historical_data=True, walk_forward_positive_ratio=wf)
        long_cnt = sum(1 for t in st.trades if t.direction == TradeDirection.LONG)
        short_cnt = sum(1 for t in st.trades if t.direction == TradeDirection.SHORT)
        summary[st.name] = {
            "experiment_id": st.name,
            "long_only": st.long_only,
            "long_trades": long_cnt,
            "short_trades": short_cnt,
            "qualification": qual.value,
            "qualification_reason": reason,
            "walk_forward_positive_ratio": wf,
            "metrics": m.model_dump(),
        }
        print(
            f"[ROUND2:TRAIN] {st.name:34s} | n={m.total_trades:4d} (L={long_cnt}/S={short_cnt}) | "
            f"net={m.net_pnl_inr:9.2f} | PF={m.profit_factor:.3f} | DD={m.max_drawdown_pct:5.2f}% | "
            f"CI={m.bootstrap_ci_95_inr} | {qual.value}",
            flush=True,
        )

    OUT_PATH.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"[SAVED] {OUT_PATH}", flush=True)


if __name__ == "__main__":
    main()
