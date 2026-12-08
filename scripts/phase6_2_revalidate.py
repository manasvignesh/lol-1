"""Phase 6.2 Independent Full-Market Revalidation Suite (50 Nifty 50 + NSE_INDEX|Nifty 50)."""

from __future__ import annotations

import csv
import json
import sqlite3
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path

from nse_assistant.analysis.context import MarketContextEngine
from nse_assistant.analysis.indicators import TechnicalAnalyzer
from nse_assistant.analysis.lifecycle import SignalLifecycleManager
from nse_assistant.analysis.pipeline import AnalysisPipeline
from nse_assistant.analysis.ranker import DataFreshness, OpportunityCandidate, OpportunityRanker
from nse_assistant.backtest.baselines import (
    EMACrossoverBaselineStrategy,
    NoTradeBaselineStrategy,
    OpeningMomentumBaselineStrategy,
)
from nse_assistant.backtest.costs import NSECostModel
from nse_assistant.backtest.simulator import (
    BacktestConfig,
    BacktestResult,
    EventDrivenBacktester,
    ExitReason,
    TradeRecord,
    _OpenPosition,
)
from nse_assistant.backtest.validation import (
    PerformanceMetrics,
    QualificationStatus,
    SplitBoundaries,
    SplitSummary,
    compute_metrics,
    qualify_strategy,
)
from nse_assistant.models import IST, CandleBar, InstrumentInfo, Timeframe
from nse_assistant.risk.daily_config import DailyTradingConfig
from nse_assistant.risk.engine import RiskAndExitEngine
from nse_assistant.risk.sizing import PositionSizer
from nse_assistant.storage.sqlite_store import SQLiteStore
from nse_assistant.strategies.base import Strategy, TradeDirection
from nse_assistant.strategies.opening_range_breakout import OpeningRangeBreakoutStrategy
from nse_assistant.strategies.trend_pullback import TrendPullbackStrategy
from nse_assistant.strategies.volume_breakout import VolumeBreakoutStrategy
from nse_assistant.strategies.vwap_mean_reversion import VWAPMeanReversionStrategy

DB_PATH = Path("data/nse_historical_50_12m.db")
UNIVERSE_CACHE = Path("data/nifty50_universe.json")
OUT_DIR = Path("reports/phase6_2")
NIFTY_INDEX_KEY = "NSE_INDEX|Nifty 50"

STRATEGY_KEYS = [
    "trend_pullback",
    "volume_breakout",
    "opening_range_breakout",
    "vwap_mean_reversion",
    "combined_4_strategies",
    "baseline_no_trade",
    "baseline_ema_crossover",
    "baseline_opening_momentum",
]


def _load_universe_and_sector_map() -> tuple[list[InstrumentInfo], dict[str, str]]:
    raw = json.loads(UNIVERSE_CACHE.read_text(encoding="utf-8"))
    instruments = [InstrumentInfo.model_validate(item) for item in raw]
    sector_map = {inst.symbol: inst.sector for inst in instruments}
    return instruments, sector_map


def _compute_split_dates(db_path: Path) -> tuple[list[date], list[date], list[date]]:
    """Compute trading-day-aligned 60/20/20 dates directly from SQLite."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    rows = conn.execute("SELECT DISTINCT substr(ts_ist, 1, 10) AS d FROM candles ORDER BY d ASC").fetchall()
    conn.close()
    days = [date.fromisoformat(r[0]) for r in rows]
    n = len(days)
    t_end = max(1, int(n * 0.6))
    v_end = max(t_end + 1, int(n * (0.6 + 0.2)))
    return days[:t_end], days[t_end:v_end], days[v_end:]


def _load_bars_for_date_range(db_path: Path, start_d: date, end_d: date) -> list[CandleBar]:
    """Load only bars within [start_d, end_d] into memory using model_construct."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    cur = conn.execute(
        """
        SELECT instrument_key, timeframe, ts_ist, open, high, low, close, volume, tick_count, is_complete
        FROM candles
        WHERE substr(ts_ist, 1, 10) >= ? AND substr(ts_ist, 1, 10) <= ?
        """,
        (start_d.isoformat(), end_d.isoformat()),
    )
    tf_cache = {tf.value: tf for tf in Timeframe}
    bars: list[CandleBar] = [
        CandleBar.model_construct(
            instrument_key=ikey,
            timeframe=tf_cache[tf_str],
            ts_ist=datetime.fromisoformat(ts_str),
            open=float(o),
            high=float(h),
            low=float(l),
            close=float(c),
            volume=int(vol),
            tick_count=int(tc),
            is_complete=bool(comp),
        )
        for ikey, tf_str, ts_str, o, h, l, c, vol, tc, comp in cur
    ]
    conn.close()
    bars.sort(key=lambda b: b.ts_ist)
    return bars


def _make_strategies(strat_key: str) -> list[Strategy]:
    if strat_key == "trend_pullback":
        return [TrendPullbackStrategy()]
    if strat_key == "volume_breakout":
        return [VolumeBreakoutStrategy()]
    if strat_key == "opening_range_breakout":
        return [OpeningRangeBreakoutStrategy()]
    if strat_key == "vwap_mean_reversion":
        return [VWAPMeanReversionStrategy()]
    if strat_key == "combined_4_strategies":
        return [
            TrendPullbackStrategy(),
            VolumeBreakoutStrategy(),
            OpeningRangeBreakoutStrategy(),
            VWAPMeanReversionStrategy(),
        ]
    if strat_key == "baseline_no_trade":
        return [NoTradeBaselineStrategy()]
    if strat_key == "baseline_ema_crossover":
        return [EMACrossoverBaselineStrategy()]
    if strat_key == "baseline_opening_momentum":
        return [OpeningMomentumBaselineStrategy()]
    raise ValueError(f"Unknown strategy key: {strat_key}")


@dataclass
class _StrategyPortfolioState:
    strat_key: str
    strategies: list[Strategy]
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


def run_shared_ta_suite(
    bars: list[CandleBar],
    instruments: list[InstrumentInfo],
    strategy_keys: list[str],
    cfg: BacktestConfig,
    data_label: str = "HISTORICAL_UPSTOX_50_WITH_INDEX",
) -> dict[str, BacktestResult]:
    """
    Execute EventDrivenBacktester logic for multiple isolated strategy portfolios while
    computing TechnicalAnalyzer + MarketContextEngine ONLY ONCE per completed bar batch.
    Produces bit-for-bit identical trades & equity curves to running EventDrivenBacktester.run()
    separately per strategy key.
    """
    bt_helper = EventDrivenBacktester(cfg)
    sizer = bt_helper.sizer

    analyzer = TechnicalAnalyzer()
    context_engine = MarketContextEngine(analyzer)

    states = [
        _StrategyPortfolioState(
            strat_key=k,
            strategies=_make_strategies(k),
            ranker=OpportunityRanker(),
            lifecycle=SignalLifecycleManager(),
            available_capital=cfg.initial_capital,
        )
        for k in strategy_keys
    ]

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

    for step_idx, ts in enumerate(ordered_timestamps):
        # 1. Exits per portfolio using completed execution bars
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
                st.available_capital = round(
                    st.available_capital + pos.capital_allocated + rec.costs.net_pnl, 2
                )
                st.open_positions.pop(key, None)

        # 2. Compute TA snapshots & market/stock context ONCE for completed bars at `ts`
        step_completed = completed_by_ts.get(ts, [])
        if step_completed:
            step_sorted = sorted(
                step_completed,
                key=lambda b: (b.timeframe.minutes, b.instrument_key, b.ts_ist),
            )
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

            # Evaluate each portfolio's isolated strategy + ranker + lifecycle
            for st in states:
                st.lifecycle.update_market_state(latest_prices, ts, DataFreshness.REPLAY)
                proposals_with_ctx = []
                for inst in instruments:
                    sctx = sctx_by_key[inst.instrument_key]
                    b1m = bars1m_by_key[inst.instrument_key]
                    for strat in st.strategies:
                        if not strat.enabled:
                            continue
                        prop = strat.evaluate(sctx, market_ctx, b1m)
                        if prop is not None:
                            proposals_with_ctx.append((prop, sctx))
                ranked = st.ranker.score_and_rank(proposals_with_ctx, market_ctx, DataFreshness.REPLAY)
                newly_qualified = st.lifecycle.submit_candidates(ranked, ts)
                for sig in newly_qualified:
                    st.signals_generated += 1
                    st.pending_entries.append(sig.candidate)

        # 3. Entries per portfolio on 1m bar opening at `ts`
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
                    current_equity = st.available_capital + sum(
                        p.capital_allocated for p in st.open_positions.values()
                    )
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

            total_equity = st.available_capital + sum(
                p.capital_allocated for p in st.open_positions.values()
            )
            st.equity_curve.append((ts, round(total_equity, 2)))

        if (step_idx + 1) % 5000 == 0:
            print(f"  [PROGRESS:{data_label}] {step_idx+1}/{len(ordered_timestamps)} steps", flush=True)

    # 4. Close remaining open positions at end of split
    out: dict[str, BacktestResult] = {}
    for st in states:
        for key, pos in list(st.open_positions.items()):
            last_b = last_bar_by_key.get(key)
            if last_b is not None:
                st.trade_seq += 1
                rec, _ = bt_helper._close_position(
                    pos, last_b.completed_at_ist, last_b.close, ExitReason.END_OF_DATA
                )
                st.trades.append(rec)
                st.available_capital = round(
                    st.available_capital + pos.capital_allocated + rec.costs.net_pnl, 2
                )
        st.open_positions.clear()
        out[st.strat_key] = BacktestResult(
            config=cfg,
            trades=st.trades,
            equity_curve=st.equity_curve,
            final_capital=round(st.available_capital, 2),
            signals_generated=st.signals_generated,
            signals_skipped_capital=st.skipped_capital,
            data_label=data_label,
        )
    return out


def verify_shared_ta_equivalence() -> None:
    """Assert shared-TA execution matches EventDrivenBacktester.run() 100% bit-for-bit on a 3-day slice."""
    instruments, _ = _load_universe_and_sector_map()
    bars = _load_bars_for_date_range(DB_PATH, date(2026, 11, 26), date(2026, 11, 30))
    cfg = BacktestConfig()
    bt = EventDrivenBacktester(cfg)
    shared = run_shared_ta_suite(bars, instruments, STRATEGY_KEYS, cfg, data_label="EQUIV_CHECK")
    for k in ("trend_pullback", "opening_range_breakout", "combined_4_strategies", "baseline_ema_crossover"):
        direct = bt.run(bars, instruments, strategies=_make_strategies(k), data_label="EQUIV_CHECK")
        sh = shared[k]
        assert sh.final_capital == direct.final_capital, f"{k} capital {sh.final_capital} != {direct.final_capital}"
        assert sh.signals_generated == direct.signals_generated, f"{k} sigs"
        assert sh.signals_skipped_capital == direct.signals_skipped_capital, f"{k} skipped"
        assert [(t.symbol, t.entry_ts_ist, t.exit_ts_ist, t.qty, t.costs.net_pnl) for t in sh.trades] == [
            (t.symbol, t.entry_ts_ist, t.exit_ts_ist, t.qty, t.costs.net_pnl) for t in direct.trades
        ], f"{k} trade mismatch!"
    print("[EQUIV CHECK] 100% bit-for-bit parity confirmed vs EventDrivenBacktester!", flush=True)


def _summarize_split(bars: list[CandleBar]) -> SplitSummary:
    if not bars:
        return SplitSummary()
    days = {b.ts_ist.date() for b in bars}
    tf_counts: dict[str, int] = defaultdict(int)
    for b in bars:
        tf_counts[b.timeframe.value] += 1
    return SplitSummary(
        start_date=min(days),
        end_date=max(days),
        trading_days=len(days),
        total_bars=len(bars),
        bars_by_timeframe=dict(sorted(tf_counts.items())),
    )


def _walk_forward_positive_ratio(trades: list[TradeRecord]) -> float:
    if len(trades) < 10:
        return 0.0
    monthly: dict[str, float] = defaultdict(float)
    for t in trades:
        monthly[t.exit_ts_ist.strftime("%Y-%m")] += t.costs.net_pnl
    if not monthly:
        return 0.0
    positives = sum(1 for pnl in monthly.values() if pnl > 0.0)
    return round(positives / len(monthly), 4)


def _compute_split_passive(bars: list[CandleBar], instruments: list[InstrumentInfo]) -> dict:
    eq_keys = {i.instrument_key for i in instruments}
    idx_bars = [b for b in bars if b.instrument_key == NIFTY_INDEX_KEY and b.timeframe == Timeframe.M5]
    nifty_stats: dict = {"bars": len(idx_bars)}
    if idx_bars:
        start_px = idx_bars[0].open
        end_px = idx_bars[-1].close
        peak = start_px
        max_dd_pct = 0.0
        for b in idx_bars:
            peak = max(peak, b.high)
            if peak > 0:
                max_dd_pct = max(max_dd_pct, (peak - b.low) / peak * 100.0)
        nifty_stats.update(
            {
                "start_ts": idx_bars[0].ts_ist.isoformat(),
                "end_ts": idx_bars[-1].ts_ist.isoformat(),
                "start_level": round(start_px, 2),
                "end_level": round(end_px, 2),
                "return_pct": round((end_px - start_px) / start_px * 100.0, 2),
                "max_drawdown_pct": round(max_dd_pct, 2),
            }
        )

    by_stock: dict[str, list[CandleBar]] = defaultdict(list)
    for b in bars:
        if b.instrument_key in eq_keys and b.timeframe == Timeframe.M15:
            by_stock[b.instrument_key].append(b)
    stock_returns = [
        (series[-1].close - series[0].open) / series[0].open * 100.0
        for series in by_stock.values()
        if series and series[0].open > 0
    ]
    eq_ret_pct = round(sum(stock_returns) / len(stock_returns), 2) if stock_returns else None
    return {
        "nifty50_index_buy_hold": nifty_stats,
        "equal_weight_50_buy_hold": {
            "stocks_covered": len(stock_returns),
            "return_pct": eq_ret_pct,
            "initial_capital_inr": 100_000.0,
            "ending_value_inr": round(100_000.0 * (1.0 + (eq_ret_pct or 0.0) / 100.0), 2),
        },
    }


def _export_trades_csv(trades: list[TradeRecord], path: Path, sector_map: dict[str, str], split_name: str) -> None:
    fieldnames = [
        "split", "trade_id", "symbol", "sector", "instrument_key", "strategy_id", "direction",
        "signal_ts_ist", "entry_ts_ist", "exit_ts_ist", "holding_minutes", "qty",
        "entry_price", "exit_price", "stop_loss", "target", "exit_reason",
        "capital_allocated", "planned_risk_inr", "risk_budget_inr",
        "gross_pnl", "buy_brokerage", "sell_brokerage", "stt", "exchange_txn",
        "sebi_charges", "ipft_charges", "stamp_duty", "gst",
        "total_statutory_and_brokerage", "entry_slippage_cost", "exit_slippage_cost",
        "spread_cost", "total_charges_and_friction", "net_pnl",
    ]
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for t in trades:
            hold_min = round((t.exit_ts_ist - t.entry_ts_ist).total_seconds() / 60.0, 2)
            c = t.costs
            writer.writerow(
                {
                    "split": split_name,
                    "trade_id": t.trade_id,
                    "symbol": t.symbol,
                    "sector": sector_map.get(t.symbol, "UNKNOWN"),
                    "instrument_key": t.instrument_key,
                    "strategy_id": t.strategy_id,
                    "direction": t.direction.value,
                    "signal_ts_ist": t.signal_ts_ist.isoformat(),
                    "entry_ts_ist": t.entry_ts_ist.isoformat(),
                    "exit_ts_ist": t.exit_ts_ist.isoformat(),
                    "holding_minutes": hold_min,
                    "qty": t.qty,
                    "entry_price": t.entry_price,
                    "exit_price": t.exit_price,
                    "stop_loss": t.stop_loss,
                    "target": t.target,
                    "exit_reason": t.exit_reason.value,
                    "capital_allocated": t.capital_allocated,
                    "planned_risk_inr": t.planned_risk_inr,
                    "risk_budget_inr": t.risk_budget_inr,
                    "gross_pnl": c.gross_pnl,
                    "buy_brokerage": c.buy_brokerage,
                    "sell_brokerage": c.sell_brokerage,
                    "stt": c.stt,
                    "exchange_txn": c.exchange_txn,
                    "sebi_charges": c.sebi_charges,
                    "ipft_charges": c.ipft_charges,
                    "stamp_duty": c.stamp_duty,
                    "gst": c.gst,
                    "total_statutory_and_brokerage": c.total_statutory_and_brokerage,
                    "entry_slippage_cost": c.entry_slippage_cost,
                    "exit_slippage_cost": c.exit_slippage_cost,
                    "spread_cost": c.spread_cost,
                    "total_charges_and_friction": c.total_charges_and_friction,
                    "net_pnl": c.net_pnl,
                }
            )


def _worker_run_split(args: tuple[str, date, date]) -> dict:
    split_name, start_d, end_d = args
    instruments, sector_map = _load_universe_and_sector_map()
    print(f"[{split_name.upper()}] Loading {start_d}..{end_d}...", flush=True)
    bars = _load_bars_for_date_range(DB_PATH, start_d, end_d)
    print(f"[{split_name.upper()}] Loaded {len(bars):,} bars. Running 8 strategies (shared TA)...", flush=True)

    summary_split = _summarize_split(bars)
    passive = _compute_split_passive(bars, instruments)

    cfg = BacktestConfig(
        initial_capital=100_000.0,
        risk_per_trade_pct=1.0,
        max_simultaneous_positions=3,
        reaction_delay_sec=5,
        slippage_pct=0.05,
        half_spread_pct=0.025,
        cost_multiplier=1.0,
        long_only=True,
    )
    results = run_shared_ta_suite(
        bars,
        instruments,
        STRATEGY_KEYS,
        cfg,
        data_label=f"HISTORICAL_UPSTOX_50_{split_name.upper()}",
    )

    strat_payload: dict[str, dict] = {}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for k, res in results.items():
        metrics = compute_metrics(res, sector_map=sector_map, bootstrap_samples=500, seed=42)
        wf_ratio = _walk_forward_positive_ratio(res.trades)
        status, reason = qualify_strategy(
            metrics,
            has_real_historical_data=True,
            walk_forward_positive_ratio=wf_ratio,
        )
        strat_payload[k] = {
            "qualification": status.value,
            "qualification_reason": reason,
            "walk_forward_positive_ratio": wf_ratio,
            "signals_generated": res.signals_generated,
            "signals_skipped_capital": res.signals_skipped_capital,
            "final_capital_inr": res.final_capital,
            "metrics": metrics.model_dump(),
        }
        if split_name == "holdout":
            json_path = OUT_DIR / f"trades_{k}.json"
            csv_path = OUT_DIR / f"trades_{k}.csv"
            json_path.write_text(
                json.dumps([t.model_dump(mode="json") for t in res.trades], indent=2),
                encoding="utf-8",
            )
            _export_trades_csv(res.trades, csv_path, sector_map, "holdout")

        print(
            f"[{split_name.upper()}] {k:26s} | trades={metrics.total_trades:4d} | "
            f"net={metrics.net_pnl_inr:10.2f} | PF={metrics.profit_factor:.3f} | "
            f"viol={metrics.risk_budget_violations} | {status.value}",
            flush=True,
        )

    return {
        "split_name": split_name,
        "split_summary": summary_split.model_dump(mode="json"),
        "passive": passive,
        "strategies": strat_payload,
    }


def _run_independent_risk_reconciliation() -> dict:
    """Reconcile simulator scenarios against PositionSizer + RiskAndExitEngine."""
    from tempfile import TemporaryDirectory

    from nse_assistant.analysis.context import MarketContext, MarketRegime, StockContext
    from nse_assistant.analysis.ranker import DataFreshness
    from nse_assistant.strategies.base import StrategyProposal

    inst = InstrumentInfo(symbol="INFY", instrument_key="NSE_EQ|INE009A01021", sector="IT")
    t_sig = datetime(2026, 11, 27, 10, 0, tzinfo=IST)
    t_ent = t_sig + timedelta(minutes=1)
    t_ext = t_sig + timedelta(minutes=2)

    class _FixtureStrat:
        strategy_id = "trend_pullback"
        enabled = True
        requires_completed_candle = True
        suitable_regimes = tuple(MarketRegime)

        def __init__(self, sl: float, tgt: float) -> None:
            self.sl = sl
            self.tgt = tgt
            self.done = False

        def evaluate(self, stock_ctx: StockContext, market_ctx: MarketContext, bars_1m: list[CandleBar]):
            if self.done or stock_ctx.snap_1m is None or stock_ctx.snap_1m.ts_ist != t_sig:
                return None
            self.done = True
            return StrategyProposal(
                instrument_key=inst.instrument_key,
                symbol=inst.symbol,
                strategy_id=self.strategy_id,
                direction=TradeDirection.LONG,
                detected_at_ist=t_sig,
                entry_low=stock_ctx.snap_1m.close,
                entry_high=stock_ctx.snap_1m.close,
                stop_loss=self.sl,
                target=self.tgt,
                gross_rr_ratio=2.5,
                invalidation_price=self.sl,
                invalidation_condition="SL breached",
                expires_at_ist=t_sig + timedelta(minutes=10),
                suitable_regimes=[MarketRegime.RANGING, MarketRegime.UNKNOWN],
                explanation="Reconciliation check",
            )

    scenarios = [
        ("target_exit", 990.0, 1025.0, 1000.0, 1030.0, 999.0, 1025.0),
        ("intraday_sl_exit", 990.0, 1025.0, 1000.0, 1001.0, 985.0, 986.0),
        ("gap_sl_exit", 990.0, 1025.0, 960.0, 965.0, 955.0, 962.0),
    ]
    cfg = BacktestConfig(initial_capital=100_000.0, risk_per_trade_pct=1.0, reaction_delay_sec=0)
    bt = EventDrivenBacktester(cfg)
    results = []
    all_passed = True

    with TemporaryDirectory() as td:
        for idx, (name, sl, tgt, o2, h2, l2, c2) in enumerate(scenarios):
            bars = [
                CandleBar(instrument_key=inst.instrument_key, timeframe=Timeframe.M1, ts_ist=t_sig, open=1000, high=1001, low=999, close=1000, volume=5000),
                CandleBar(instrument_key=inst.instrument_key, timeframe=Timeframe.M1, ts_ist=t_ent, open=1000, high=1000, low=999, close=1000, volume=5000),
                CandleBar(instrument_key=inst.instrument_key, timeframe=Timeframe.M1, ts_ist=t_ext, open=o2, high=h2, low=l2, close=c2, volume=5000),
            ]
            sim_res = bt.run(bars, [inst], strategies=[_FixtureStrat(sl, tgt)])
            sim_tr = sim_res.trades[0]
            sim_m = compute_metrics(sim_res)

            store = SQLiteStore(Path(td) / f"rec_{idx}.db")
            live_cfg = DailyTradingConfig(
                session_date=date(2026, 11, 27),
                daily_capital_inr=100_000.0,
                risk_per_trade_pct=1.0,
                mode="research_paper",
            )
            eng = RiskAndExitEngine(store, live_cfg, strategy_statuses={"trend_pullback": QualificationStatus.PASSED})
            eng.eligibility.sizer = PositionSizer(NSECostModel(), cfg.slippage_pct, cfg.half_spread_pct)
            cand = OpportunityCandidate(
                instrument_key=inst.instrument_key,
                symbol=inst.symbol,
                strategy_id="trend_pullback",
                direction=TradeDirection.LONG,
                detected_at_ist=t_sig,
                expires_at_ist=t_sig + timedelta(minutes=10),
                entry_range=(1000.0, 1000.0),
                stop_loss=sl,
                target=tgt,
                gross_rr_ratio=2.5,
                ranking_score=80.0,
                explanation="Reconcile",
                invalidation_price=sl,
                invalidation_condition="SL",
                data_freshness=DataFreshness.REPLAY,
                market_context={"sector": inst.sector},
            )
            dec, pos = eng.evaluate_and_reserve(cand, t_ent)
            assert dec.eligible and pos is not None
            eng.positions.confirm_entry(pos.position_id, actual_entry_price=sim_tr.entry_price, actual_qty=sim_tr.qty, now_ist=t_ent)
            closed = eng.positions.confirm_exit(pos.position_id, actual_exit_price=sim_tr.exit_price, exit_reason=sim_tr.exit_reason.value, now_ist=t_ext)
            snap = eng.ledger.snapshot()
            store.close()

            diffs = {
                "qty_diff": abs(pos.proposed_qty - sim_tr.qty),
                "capital_reserved_diff": round(abs(pos.reserved_capital_inr - sim_tr.capital_allocated), 4),
                "planned_risk_diff": round(abs(pos.planned_risk_inr - sim_tr.planned_risk_inr), 4),
                "charges_diff": round(abs(closed.realized_charges_inr - sim_tr.costs.total_statutory_and_brokerage), 4),
                "net_pnl_diff": round(abs(closed.realized_net_pnl_inr - sim_tr.costs.net_pnl), 4),
                "available_capital_diff": round(abs(snap.available_capital_inr - sim_res.final_capital), 4),
                "daily_loss_diff": round(abs(min(0.0, snap.realized_pnl_inr) - min(0.0, sim_m.net_pnl_inr)), 4),
            }
            passed = all(v <= 0.01 for v in diffs.values())
            all_passed = all_passed and passed
            results.append(
                {
                    "scenario": name,
                    "passed": passed,
                    "simulator": {
                        "qty": sim_tr.qty,
                        "capital_allocated": sim_tr.capital_allocated,
                        "planned_risk_inr": sim_tr.planned_risk_inr,
                        "statutory_charges_inr": sim_tr.costs.total_statutory_and_brokerage,
                        "net_pnl_inr": sim_tr.costs.net_pnl,
                        "final_capital_inr": sim_res.final_capital,
                        "exit_reason": sim_tr.exit_reason.value,
                    },
                    "live_risk_engine": {
                        "qty": pos.proposed_qty,
                        "reserved_capital_inr": pos.reserved_capital_inr,
                        "planned_risk_inr": pos.planned_risk_inr,
                        "realized_charges_inr": closed.realized_charges_inr,
                        "realized_net_pnl_inr": closed.realized_net_pnl_inr,
                        "available_capital_inr": snap.available_capital_inr,
                        "mode": live_cfg.mode,
                    },
                    "diffs": diffs,
                }
            )
    return {"all_passed": all_passed, "scenarios": results}


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    verify_shared_ta_equivalence()

    reconcile = _run_independent_risk_reconciliation()
    (OUT_DIR / "risk_reconciliation.json").write_text(json.dumps(reconcile, indent=2), encoding="utf-8")
    print(f"[RECONCILE] all_passed={reconcile['all_passed']}", flush=True)

    train_d, val_d, hold_d = _compute_split_dates(DB_PATH)
    split_tasks = [
        ("train", train_d[0], train_d[-1]),
        ("holdout", hold_d[0], hold_d[-1]),
        ("validation", val_d[0], val_d[-1]),
    ]
    print(
        f"[SPLIT DATES] train={train_d[0]}..{train_d[-1]} ({len(train_d)}d), "
        f"val={val_d[0]}..{val_d[-1]} ({len(val_d)}d), "
        f"holdout={hold_d[0]}..{hold_d[-1]} ({len(hold_d)}d)",
        flush=True,
    )

    by_split: dict[str, dict] = {}
    with ProcessPoolExecutor(max_workers=2) as pool:
        for res in pool.map(_worker_run_split, split_tasks):
            by_split[res["split_name"]] = res

    bounds = {
        "train": by_split["train"]["split_summary"],
        "validation": by_split["validation"]["split_summary"],
        "holdout": by_split["holdout"]["split_summary"],
    }
    (OUT_DIR / "split_boundaries.json").write_text(json.dumps(bounds, indent=2), encoding="utf-8")

    strategies_out: dict[str, dict] = {}
    for k in STRATEGY_KEYS:
        strategies_out[k] = {
            "strategy_id": k,
            "trade_log_json": str(OUT_DIR / f"trades_{k}.json"),
            "trade_log_csv": str(OUT_DIR / f"trades_{k}.csv"),
            "splits": {
                "train": by_split["train"]["strategies"][k],
                "validation": by_split["validation"]["strategies"][k],
                "holdout": by_split["holdout"]["strategies"][k],
            },
        }

    benchmark_payload = {
        "passive_benchmarks": {
            "train": by_split["train"]["passive"],
            "validation": by_split["validation"]["passive"],
            "holdout": by_split["holdout"]["passive"],
        },
        "simulated_baselines": {
            k: strategies_out[k]
            for k in ("baseline_no_trade", "baseline_ema_crossover", "baseline_opening_momentum")
        },
    }
    (OUT_DIR / "benchmark_metrics.json").write_text(json.dumps(benchmark_payload, indent=2), encoding="utf-8")

    comparison_payload = {
        "dataset": str(DB_PATH),
        "survivorship_bias_label": "CURRENT_CONSTITUENTS_SURVIVORSHIP_BIAS_PRESENT",
        "nifty50_index_connected": True,
        "lookahead_fixed": True,
        "unified_cost_aware_sizing": True,
        "split_boundaries": bounds,
        "strategies": strategies_out,
    }
    (OUT_DIR / "strategy_comparison.json").write_text(json.dumps(comparison_payload, indent=2), encoding="utf-8")
    print("[COMPLETE] All Phase 6.2 reports & trade logs exported cleanly.", flush=True)


if __name__ == "__main__":
    main()
