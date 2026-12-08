"""Event-driven chronological backtesting engine reusing Phase 2 AnalysisPipeline & Phase 4 PositionSizer."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, time
from enum import StrEnum

from pydantic import BaseModel, Field

from nse_assistant.analysis.pipeline import AnalysisPipeline
from nse_assistant.analysis.ranker import DataFreshness, OpportunityCandidate
from nse_assistant.backtest.costs import CostBreakdown, NSECostModel
from nse_assistant.models import CandleBar, InstrumentInfo, Timeframe
from nse_assistant.risk.sizing import PositionSizer
from nse_assistant.strategies.base import Strategy, TradeDirection


class ExitReason(StrEnum):
    STOP_LOSS = "STOP_LOSS"
    STOP_LOSS_GAP = "STOP_LOSS_GAP"
    STOP_LOSS_AMBIGUOUS = "STOP_LOSS_AMBIGUOUS"
    TARGET = "TARGET"
    EOD_CLOSE = "EOD_CLOSE"
    END_OF_DATA = "END_OF_DATA"


class BacktestConfig(BaseModel):
    """Configuration for realistic NSE cash-equity intraday backtesting."""

    initial_capital: float = Field(default=100_000.0, gt=0)
    risk_per_trade_pct: float = Field(default=1.0, gt=0, le=10.0)
    max_simultaneous_positions: int = Field(default=3, ge=1)
    reaction_delay_sec: int = Field(default=5, ge=0, le=60)
    slippage_pct: float = Field(default=0.05, ge=0.0, le=2.0)
    half_spread_pct: float = Field(default=0.025, ge=0.0, le=1.0)
    eod_square_off_time: time = time(15, 20)
    cost_multiplier: float = Field(default=1.0, gt=0)
    long_only: bool = True


class TradeRecord(BaseModel):
    """Machine-readable record of a single simulated round-trip trade."""

    trade_id: int
    symbol: str
    instrument_key: str
    strategy_id: str
    direction: TradeDirection
    signal_ts_ist: datetime
    entry_ts_ist: datetime
    exit_ts_ist: datetime
    reaction_delay_sec: int
    qty: int
    entry_price: float
    exit_price: float
    stop_loss: float
    target: float
    exit_reason: ExitReason
    capital_allocated: float
    planned_risk_inr: float = 0.0
    risk_budget_inr: float = 0.0
    costs: CostBreakdown


@dataclass
class _OpenPosition:
    trade_id: int
    candidate: OpportunityCandidate
    qty: int
    entry_price: float
    entry_ts_ist: datetime
    entry_slippage_inr: float
    entry_spread_inr: float
    capital_allocated: float
    planned_risk_inr: float
    risk_budget_inr: float


class BacktestResult(BaseModel):
    """Complete output of an event-driven backtest run."""

    config: BacktestConfig
    trades: list[TradeRecord]
    equity_curve: list[tuple[datetime, float]]
    final_capital: float
    signals_generated: int
    signals_skipped_capital: int
    data_label: str = "UNSPECIFIED"


class EventDrivenBacktester:
    """Chronological simulator with explicit candle-completion semantics and unified PositionSizer."""

    def __init__(
        self,
        config: BacktestConfig | None = None,
        cost_model: NSECostModel | None = None,
    ) -> None:
        self.config = config or BacktestConfig()
        self.cost_model = cost_model or NSECostModel(cost_multiplier=self.config.cost_multiplier)
        self.sizer = PositionSizer(
            cost_model=self.cost_model,
            slippage_pct=self.config.slippage_pct,
            half_spread_pct=self.config.half_spread_pct,
        )

    def run(
        self,
        bars: list[CandleBar],
        instruments: list[InstrumentInfo],
        strategies: list[Strategy] | None = None,
        data_label: str = "HISTORICAL",
    ) -> BacktestResult:
        """Replay completed bars strictly at their completion timestamps (zero look-ahead)."""
        pipeline = AnalysisPipeline(strategies=strategies)
        available_capital = self.config.initial_capital
        open_positions: dict[str, _OpenPosition] = {}
        pending_entries: list[OpportunityCandidate] = []
        trades: list[TradeRecord] = []
        equity_curve: list[tuple[datetime, float]] = []
        trade_seq = 0
        signals_generated = 0
        skipped_capital = 0

        # Deduplicate bars by (instrument_key, timeframe, ts_ist)
        dedup_map: dict[tuple[str, Timeframe, datetime], CandleBar] = {}
        for b in bars:
            if b.is_complete:
                dedup_map[(b.instrument_key, b.timeframe, b.ts_ist)] = b

        has_m1 = any(b.timeframe == Timeframe.M1 for b in dedup_map.values())
        exec_by_open: dict[datetime, dict[str, CandleBar]] = defaultdict(dict)
        completed_by_ts: dict[datetime, list[CandleBar]] = defaultdict(list)
        completed_exec_by_ts: dict[datetime, dict[str, CandleBar]] = defaultdict(dict)

        for b in dedup_map.values():
            comp_ts = b.completed_at_ist
            completed_by_ts[comp_ts].append(b)
            if (has_m1 and b.timeframe == Timeframe.M1) or not has_m1:
                exec_by_open[b.ts_ist][b.instrument_key] = b
                completed_exec_by_ts[comp_ts][b.instrument_key] = b

        ordered_timestamps = sorted(set(exec_by_open.keys()) | set(completed_by_ts.keys()))
        last_bar_by_key: dict[str, CandleBar] = {}

        for ts in ordered_timestamps:
            # 1. Check exits for open positions using execution bars that just completed at `ts`
            finished_exec = completed_exec_by_ts.get(ts, {})
            if finished_exec:
                last_bar_by_key.update(finished_exec)
            for key in list(open_positions.keys()):
                bar = finished_exec.get(key)
                if bar is None:
                    continue
                pos = open_positions[key]
                exit_info = self._check_exit(pos, bar)
                if exit_info is None:
                    continue
                raw_exit_px, reason = exit_info
                trade_seq += 1
                rec, _ = self._close_position(pos, ts, raw_exit_px, reason)
                trades.append(rec)
                available_capital = round(
                    available_capital + pos.capital_allocated + rec.costs.net_pnl, 2
                )
                open_positions.pop(key, None)

            # 2. Feed ONLY candles whose completed_at_ist == ts (deterministic M1 -> M5 -> M15 order)
            step_completed = completed_by_ts.get(ts, [])
            if step_completed:
                step_completed_sorted = sorted(
                    step_completed,
                    key=lambda b: (b.timeframe.minutes, b.instrument_key, b.ts_ist),
                )
                newly_qualified = pipeline.process_completed_bars(
                    step_completed_sorted,
                    instruments,
                    freshness=DataFreshness.REPLAY,
                    now_ist=ts,
                )
                for sig in newly_qualified:
                    signals_generated += 1
                    pending_entries.append(sig.candidate)

            # 3. Execute pending entries on the 1m bar opening at `ts` (after signal completion)
            open_exec = exec_by_open.get(ts, {})
            if pending_entries and open_exec:
                remaining_pending: list[OpportunityCandidate] = []
                for cand in pending_entries:
                    if self.config.long_only and cand.direction != TradeDirection.LONG:
                        continue
                    if cand.instrument_key in open_positions:
                        continue
                    if ts >= cand.expires_at_ist or ts.time() >= self.config.eod_square_off_time:
                        continue
                    if len(open_positions) >= self.config.max_simultaneous_positions:
                        skipped_capital += 1
                        continue
                    bar = open_exec.get(cand.instrument_key)
                    if bar is None:
                        remaining_pending.append(cand)
                        continue

                    base_entry = self._compute_delayed_open(bar)
                    current_equity = available_capital + sum(
                        p.capital_allocated for p in open_positions.values()
                    )
                    risk_budget = round(
                        current_equity * (self.config.risk_per_trade_pct / 100.0), 2
                    )
                    sizing = self.sizer.calculate_size(
                        trade_date=ts.date(),
                        available_capital_inr=available_capital,
                        risk_budget_inr=risk_budget,
                        entry_price=base_entry,
                        stop_loss=cand.stop_loss,
                        target=cand.target,
                    )
                    if not sizing.approved or sizing.qty <= 0:
                        skipped_capital += 1
                        continue

                    alloc = sizing.capital_required_inr
                    if alloc > available_capital:
                        skipped_capital += 1
                        continue

                    available_capital = round(available_capital - alloc, 2)
                    entry_slip_total = round(
                        base_entry * (self.config.slippage_pct / 100.0) * sizing.qty, 4
                    )
                    entry_spread_total = round(
                        base_entry * (self.config.half_spread_pct / 100.0) * sizing.qty, 4
                    )
                    open_positions[cand.instrument_key] = _OpenPosition(
                        trade_id=trade_seq + len(open_positions) + 1,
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
                pending_entries = remaining_pending

            total_equity = available_capital + sum(
                p.capital_allocated for p in open_positions.values()
            )
            equity_curve.append((ts, round(total_equity, 2)))

        # Close any remaining open positions at end of dataset
        for key, pos in list(open_positions.items()):
            last_b = last_bar_by_key.get(key)
            if last_b is not None:
                trade_seq += 1
                rec, _ = self._close_position(
                    pos, last_b.completed_at_ist, last_b.close, ExitReason.END_OF_DATA
                )
                trades.append(rec)
                available_capital = round(
                    available_capital + pos.capital_allocated + rec.costs.net_pnl, 2
                )
        open_positions.clear()

        return BacktestResult(
            config=self.config,
            trades=trades,
            equity_curve=equity_curve,
            final_capital=round(available_capital, 2),
            signals_generated=signals_generated,
            signals_skipped_capital=skipped_capital,
            data_label=data_label,
        )

    def _compute_delayed_open(self, bar: CandleBar) -> float:
        delay_frac = min(self.config.reaction_delay_sec / 60.0, 1.0)
        adverse_drift = max(0.0, bar.high - bar.open) * 0.5 * delay_frac
        return round(bar.open + adverse_drift, 2)

    def _check_exit(
        self, pos: _OpenPosition, bar: CandleBar
    ) -> tuple[float, ExitReason] | None:
        sl = pos.candidate.stop_loss
        tgt = pos.candidate.target

        if bar.open <= sl:
            return bar.open, ExitReason.STOP_LOSS_GAP

        hit_sl = bar.low <= sl
        hit_tgt = bar.high >= tgt

        if hit_sl and hit_tgt:
            return sl, ExitReason.STOP_LOSS_AMBIGUOUS
        if hit_sl:
            return sl, ExitReason.STOP_LOSS
        if hit_tgt:
            return tgt, ExitReason.TARGET
        if bar.ts_ist.time() >= self.config.eod_square_off_time:
            return bar.close, ExitReason.EOD_CLOSE
        return None

    def _close_position(
        self,
        pos: _OpenPosition,
        exit_ts: datetime,
        raw_exit_price: float,
        reason: ExitReason,
    ) -> tuple[TradeRecord, float]:
        exit_slip = raw_exit_price * (self.config.slippage_pct / 100.0)
        exit_spread = raw_exit_price * (self.config.half_spread_pct / 100.0)
        fill_exit = round(max(0.05, raw_exit_price - exit_slip - exit_spread), 2)

        costs = self.cost_model.calculate_round_trip(
            trade_date=exit_ts.date(),
            qty=pos.qty,
            entry_price=pos.entry_price,
            exit_price=fill_exit,
            entry_slippage_inr=pos.entry_slippage_inr,
            exit_slippage_inr=exit_slip * pos.qty,
            spread_cost_inr=pos.entry_spread_inr + (exit_spread * pos.qty),
            friction_included_in_prices=True,
        )
        rec = TradeRecord(
            trade_id=pos.trade_id,
            symbol=pos.candidate.symbol,
            instrument_key=pos.candidate.instrument_key,
            strategy_id=pos.candidate.strategy_id,
            direction=pos.candidate.direction,
            signal_ts_ist=pos.candidate.detected_at_ist,
            entry_ts_ist=pos.entry_ts_ist,
            exit_ts_ist=exit_ts,
            reaction_delay_sec=self.config.reaction_delay_sec,
            qty=pos.qty,
            entry_price=pos.entry_price,
            exit_price=fill_exit,
            stop_loss=pos.candidate.stop_loss,
            target=pos.candidate.target,
            exit_reason=reason,
            capital_allocated=pos.capital_allocated,
            planned_risk_inr=pos.planned_risk_inr,
            risk_budget_inr=pos.risk_budget_inr,
            costs=costs,
        )
        return rec, pos.capital_allocated + costs.net_pnl
