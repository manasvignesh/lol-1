"""Event-driven chronological backtesting engine reusing Phase 2 AnalysisPipeline."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, time
from enum import StrEnum

from pydantic import BaseModel, Field

from nse_assistant.analysis.pipeline import AnalysisPipeline
from nse_assistant.analysis.ranker import DataFreshness, OpportunityCandidate
from nse_assistant.backtest.costs import CostBreakdown, NSECostModel
from nse_assistant.models import CandleBar, InstrumentInfo, Timeframe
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
    """Chronological simulator reusing Phase 2 AnalysisPipeline with zero look-ahead."""

    def __init__(
        self,
        config: BacktestConfig | None = None,
        cost_model: NSECostModel | None = None,
    ) -> None:
        self.config = config or BacktestConfig()
        self.cost_model = cost_model or NSECostModel(cost_multiplier=self.config.cost_multiplier)

    def run(
        self,
        bars: list[CandleBar],
        instruments: list[InstrumentInfo],
        strategies: list[Strategy] | None = None,
        data_label: str = "HISTORICAL",
    ) -> BacktestResult:
        """Replay completed bars chronologically and simulate manual-delay execution."""
        pipeline = AnalysisPipeline(strategies=strategies)
        available_capital = self.config.initial_capital
        open_positions: dict[str, _OpenPosition] = {}
        pending_entries: list[OpportunityCandidate] = []
        trades: list[TradeRecord] = []
        equity_curve: list[tuple[datetime, float]] = []
        trade_seq = 0
        signals_generated = 0
        skipped_capital = 0

        bars_by_ts: dict[datetime, list[CandleBar]] = defaultdict(list)
        for b in bars:
            if b.is_complete:
                bars_by_ts[b.ts_ist].append(b)

        ordered_timestamps = sorted(bars_by_ts.keys())
        last_bar_by_key: dict[str, CandleBar] = {}

        for ts in ordered_timestamps:
            step_bars = bars_by_ts[ts]
            m1_bars = {b.instrument_key: b for b in step_bars if b.timeframe == Timeframe.M1}
            finest_bars = m1_bars if m1_bars else {b.instrument_key: b for b in step_bars}
            last_bar_by_key.update(finest_bars)

            # 1. Evaluate exits on open positions using current bar
            for key in list(open_positions.keys()):
                bar = finest_bars.get(key)
                if bar is None:
                    continue
                pos = open_positions[key]
                exit_info = self._check_exit(pos, bar)
                if exit_info is None:
                    continue
                raw_exit_px, reason = exit_info
                trade_seq += 1
                rec, net_proceeds = self._close_position(pos, bar.ts_ist, raw_exit_px, reason)
                trades.append(rec)
                available_capital += pos.capital_allocated + rec.costs.net_pnl
                open_positions.pop(key, None)

            # 2. Execute pending entries generated on prior bars (strictly no look-ahead)
            if pending_entries:
                for cand in pending_entries:
                    if self.config.long_only and cand.direction != TradeDirection.LONG:
                        continue
                    if cand.instrument_key in open_positions:
                        continue
                    if len(open_positions) >= self.config.max_simultaneous_positions:
                        skipped_capital += 1
                        continue
                    if ts >= cand.expires_at_ist or ts.time() >= self.config.eod_square_off_time:
                        continue
                    bar = finest_bars.get(cand.instrument_key)
                    if bar is None:
                        continue

                    entry_px, slip_per_share, spread_per_share = self._compute_entry_fill(bar)
                    if entry_px <= cand.stop_loss:
                        continue

                    risk_budget = self.config.initial_capital * (self.config.risk_per_trade_pct / 100.0)
                    risk_per_share = max(entry_px - cand.stop_loss, 0.05)
                    qty_by_risk = int(risk_budget // risk_per_share)
                    qty_by_cash = int(available_capital // entry_px)
                    qty = min(qty_by_risk, qty_by_cash)
                    if qty <= 0:
                        skipped_capital += 1
                        continue

                    alloc = round(qty * entry_px, 2)
                    available_capital -= alloc
                    open_positions[cand.instrument_key] = _OpenPosition(
                        trade_id=trade_seq + len(open_positions) + 1,
                        candidate=cand,
                        qty=qty,
                        entry_price=entry_px,
                        entry_ts_ist=ts,
                        entry_slippage_inr=slip_per_share * qty,
                        entry_spread_inr=spread_per_share * qty,
                        capital_allocated=alloc,
                    )
                pending_entries = []

            # 3. Feed current completed bars into Phase 2 AnalysisPipeline
            newly_qualified = pipeline.process_completed_bars(
                step_bars,
                instruments,
                freshness=DataFreshness.REPLAY,
                now_ist=ts,
            )
            for sig in newly_qualified:
                signals_generated += 1
                pending_entries.append(sig.candidate)

            total_equity = available_capital + sum(p.capital_allocated for p in open_positions.values())
            equity_curve.append((ts, round(total_equity, 2)))

        # Close any remaining open positions at end of dataset
        for key, pos in list(open_positions.items()):
            last_b = last_bar_by_key.get(key)
            if last_b is not None:
                rec, _ = self._close_position(
                    pos, last_b.ts_ist, last_b.close, ExitReason.END_OF_DATA
                )
                trades.append(rec)
                available_capital += pos.capital_allocated + rec.costs.net_pnl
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

    def _compute_entry_fill(self, bar: CandleBar) -> tuple[float, float, float]:
        delay_frac = min(self.config.reaction_delay_sec / 60.0, 1.0)
        adverse_drift = max(0.0, bar.high - bar.open) * 0.5 * delay_frac
        base = bar.open + adverse_drift
        slip = base * (self.config.slippage_pct / 100.0)
        spread = base * (self.config.half_spread_pct / 100.0)
        return round(base + slip + spread, 2), slip, spread

    def _check_exit(
        self, pos: _OpenPosition, bar: CandleBar
    ) -> tuple[float, ExitReason] | None:
        sl = pos.candidate.stop_loss
        tgt = pos.candidate.target

        # 1. Gap through stop-loss on open
        if bar.open <= sl:
            return bar.open, ExitReason.STOP_LOSS_GAP

        hit_sl = bar.low <= sl
        hit_tgt = bar.high >= tgt

        # 2. Ambiguous candle touching both SL and target -> conservative SL first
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
            costs=costs,
        )
        return rec, pos.capital_allocated + costs.net_pnl
