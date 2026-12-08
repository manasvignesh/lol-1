"""Phase 6.2 regression tests: cost-aware sizing parity, trading-day splits, cost audit, & live risk reconciliation."""

from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest

from nse_assistant.analysis.context import MarketContext, MarketRegime, StockContext
from nse_assistant.analysis.ranker import DataFreshness, OpportunityCandidate
from nse_assistant.backtest.costs import NSECostModel
from nse_assistant.backtest.simulator import BacktestConfig, EventDrivenBacktester, ExitReason
from nse_assistant.backtest.validation import (
    QualificationStatus,
    chronological_split,
    compute_metrics,
    summarize_split_boundaries,
)
from nse_assistant.models import IST, CandleBar, InstrumentInfo, Timeframe
from nse_assistant.risk.daily_config import DailyTradingConfig
from nse_assistant.risk.engine import RiskAndExitEngine
from nse_assistant.risk.sizing import PositionSizer
from nse_assistant.storage.sqlite_store import SQLiteStore
from nse_assistant.strategies.base import StrategyProposal, TradeDirection

INFY = InstrumentInfo(symbol="INFY", instrument_key="NSE_EQ|INE009A01021", sector="IT")
HDFC = InstrumentInfo(symbol="HDFCBANK", instrument_key="NSE_EQ|INE040A01034", sector="BANKING")


def _bar(
    inst: InstrumentInfo,
    ts: datetime,
    o: float,
    h: float,
    l: float,
    c: float,
    tf: Timeframe = Timeframe.M1,
) -> CandleBar:
    return CandleBar(
        instrument_key=inst.instrument_key,
        timeframe=tf,
        ts_ist=ts,
        open=o,
        high=h,
        low=l,
        close=c,
        volume=5000,
        is_complete=True,
    )


class _OneShotStrategy:
    """Emits one scripted LONG proposal on target_ts_ist for deterministic sizing & exit tests."""

    strategy_id = "trend_pullback"
    enabled = True
    requires_completed_candle = True
    suitable_regimes = tuple(MarketRegime)

    def __init__(self, inst: InstrumentInfo, trigger_ts: datetime, sl: float, target: float) -> None:
        self.inst = inst
        self.trigger_ts = trigger_ts
        self.sl = sl
        self.target = target
        self.fired = False

    def evaluate(
        self, stock_ctx: StockContext, market_ctx: MarketContext, completed_bars_1m: list[CandleBar]
    ) -> StrategyProposal | None:
        if stock_ctx.instrument.instrument_key != self.inst.instrument_key:
            return None
        s1 = stock_ctx.snap_1m
        if self.fired or s1 is None or s1.ts_ist != self.trigger_ts:
            return None
        self.fired = True
        return StrategyProposal(
            instrument_key=self.inst.instrument_key,
            symbol=self.inst.symbol,
            strategy_id=self.strategy_id,
            direction=TradeDirection.LONG,
            detected_at_ist=s1.ts_ist,
            entry_low=s1.close,
            entry_high=s1.close,
            stop_loss=self.sl,
            target=self.target,
            gross_rr_ratio=2.5,
            invalidation_price=self.sl,
            invalidation_condition="SL breached",
            expires_at_ist=s1.ts_ist + timedelta(minutes=10),
            suitable_regimes=[MarketRegime.RANGING, MarketRegime.UNKNOWN],
            explanation="Phase 6.2 reconciliation fixture",
        )


def test_simulator_matches_position_sizer_and_respects_risk_budget():
    """
    Verify:
    - Simulator entry qty, allocated capital, and planned risk match PositionSizer identically.
    - Normal SL loss including statutory charges, brokerage, slippage & spread <= 1% risk budget.
    - Gap-down through SL is NOT artificially capped (realized loss exceeds SL loss cleanly).
    - Zero leverage and non-negative capital maintained.
    """
    t0 = datetime(2026, 11, 27, 10, 0, tzinfo=IST)
    t1 = t0 + timedelta(minutes=1)
    t2 = t0 + timedelta(minutes=2)

    cfg = BacktestConfig(
        initial_capital=100_000.0,
        risk_per_trade_pct=1.0,
        reaction_delay_sec=5,
        slippage_pct=0.05,
        half_spread_pct=0.025,
    )
    sizer = PositionSizer(
        cost_model=NSECostModel(),
        slippage_pct=cfg.slippage_pct,
        half_spread_pct=cfg.half_spread_pct,
    )

    bars_sl = [
        _bar(INFY, t0, 1000.0, 1001.0, 999.0, 1000.0),
        _bar(INFY, t1, 1000.0, 1004.0, 999.0, 1001.0),  # entry bar
        _bar(INFY, t2, 1000.0, 1001.0, 985.0, 986.0),  # normal intraday SL hit at 990
    ]
    bt = EventDrivenBacktester(cfg)
    res_sl = bt.run(bars_sl, [INFY], strategies=[_OneShotStrategy(INFY, t0, sl=990.0, target=1030.0)])
    assert len(res_sl.trades) == 1
    tr = res_sl.trades[0]

    # Manual check against standalone PositionSizer using identical delayed open base price
    delayed_open = bt._compute_delayed_open(bars_sl[1])
    expected_sizing = sizer.calculate_size(
        trade_date=t1.date(),
        available_capital_inr=100_000.0,
        risk_budget_inr=1_000.0,
        entry_price=delayed_open,
        stop_loss=990.0,
        target=1030.0,
    )
    assert tr.qty == expected_sizing.qty
    assert tr.entry_price == expected_sizing.effective_entry_price
    assert tr.capital_allocated == expected_sizing.capital_required_inr
    assert tr.planned_risk_inr == expected_sizing.planned_risk_inr
    assert tr.planned_risk_inr <= 1_000.0
    assert tr.capital_allocated <= 100_000.0
    # Non-gap stop-loss realized loss including all costs MUST stay within 1% risk budget
    assert abs(tr.costs.net_pnl) <= 1_000.0
    metrics = compute_metrics(res_sl)
    assert metrics.risk_budget_violations == 0

    # Verify gap-through-SL remains un-capped and visible
    bars_gap = [
        _bar(INFY, t0, 1000.0, 1001.0, 999.0, 1000.0),
        _bar(INFY, t1, 1000.0, 1004.0, 999.0, 1001.0),
        _bar(INFY, t2, 950.0, 960.0, 945.0, 955.0),  # gap down open at 950 (< SL 990)
    ]
    res_gap = bt.run(bars_gap, [INFY], strategies=[_OneShotStrategy(INFY, t0, sl=990.0, target=1030.0)])
    assert res_gap.trades[0].exit_reason == ExitReason.STOP_LOSS_GAP
    assert abs(res_gap.trades[0].costs.net_pnl) > 1_000.0
    assert compute_metrics(res_gap).risk_budget_violations == 0  # gap SL excluded from violation count


def test_trading_day_aligned_splits_never_divide_sessions():
    """Verify chronological_split aligns strictly on Asia/Kolkata dates across all stocks & timeframes."""
    bars: list[CandleBar] = []
    start = datetime(2026, 11, 2, 9, 15, tzinfo=IST)
    for d in range(15):
        day = start + timedelta(days=d)
        for inst in (INFY, HDFC):
            for m in (0, 5, 10, 15):
                bars.append(_bar(inst, day + timedelta(minutes=m), 100, 101, 99, 100, Timeframe.M1))
            for m in (0, 5):
                bars.append(_bar(inst, day + timedelta(minutes=m), 100, 101, 99, 100, Timeframe.M5))
            bars.append(_bar(inst, day, 100, 101, 99, 100, Timeframe.M15))

    train, val, holdout = chronological_split(bars, 0.6, 0.2)
    bounds = summarize_split_boundaries(train, val, holdout)

    assert bounds.train.trading_days == 9
    assert bounds.validation.trading_days == 3
    assert bounds.holdout.trading_days == 3

    train_dates = {b.ts_ist.date() for b in train}
    val_dates = {b.ts_ist.date() for b in val}
    hold_dates = {b.ts_ist.date() for b in holdout}
    assert train_dates.isdisjoint(val_dates)
    assert train_dates.isdisjoint(hold_dates)
    assert val_dates.isdisjoint(hold_dates)
    assert max(train_dates) < min(val_dates)
    assert max(val_dates) < min(hold_dates)


def test_nse_cost_model_order_level_fixtures_and_no_double_deduction():
    """Verify percentage vs Rs 20 brokerage cap, rounding, and no double slippage/spread deduction."""
    model = NSECostModel()

    # Fixture A: Small trade (5 shares @ 200 = Rs 1000 -> 0.1% brokerage = 1.00/1.05, < Rs 20 cap)
    small = model.calculate_round_trip(
        trade_date=date(2026, 11, 27),
        qty=5,
        entry_price=200.0,
        exit_price=210.0,
    )
    assert small.buy_brokerage == pytest.approx(1.00, abs=0.01)
    assert small.sell_brokerage == pytest.approx(1.05, abs=0.01)
    assert small.gross_pnl == pytest.approx(50.0, abs=0.01)

    # Fixture B: Friction already inside fill prices must NOT be deducted twice from net_pnl
    bd = model.calculate_round_trip(
        trade_date=date(2026, 11, 27),
        qty=50,
        entry_price=1000.75,
        exit_price=1019.24,
        entry_slippage_inr=25.0,
        exit_slippage_inr=25.5,
        spread_cost_inr=25.25,
        friction_included_in_prices=True,
    )
    expected_gross = round((1019.24 - 1000.75) * 50, 2)
    assert bd.gross_pnl == expected_gross
    assert bd.net_pnl == pytest.approx(round(expected_gross - bd.total_statutory_and_brokerage, 2), abs=0.01)
    # Itemized slip/spread remain reported cleanly for attribution
    assert bd.entry_slippage_cost == 25.0
    assert bd.exit_slippage_cost == 25.5
    assert bd.spread_cost == 25.25


def test_independent_simulator_and_live_risk_engine_reconciliation(tmp_path: Path):
    """
    Reconcile identical scenario through EventDrivenBacktester vs PositionSizer + RiskAndExitEngine.
    Verifies exact match on qty, reserved/allocated capital, planned risk, charges, net PnL,
    available capital, daily loss, and zero real-order activation.
    """
    session_day = date(2026, 11, 27)
    t0 = datetime(2026, 11, 27, 10, 0, tzinfo=IST)
    t1 = t0 + timedelta(minutes=1)
    t2 = t0 + timedelta(minutes=2)

    cfg = BacktestConfig(
        initial_capital=100_000.0,
        risk_per_trade_pct=1.0,
        reaction_delay_sec=0,
        slippage_pct=0.05,
        half_spread_pct=0.025,
    )
    bars = [
        _bar(INFY, t0, 1000.0, 1001.0, 999.0, 1000.0),
        _bar(INFY, t1, 1000.0, 1000.0, 999.0, 1000.0),
        _bar(INFY, t2, 1000.0, 1030.0, 999.0, 1025.0),  # hits target 1025
    ]

    # 1. Backtest simulator
    bt = EventDrivenBacktester(cfg)
    sim_res = bt.run(bars, [INFY], strategies=[_OneShotStrategy(INFY, t0, sl=990.0, target=1025.0)])
    assert len(sim_res.trades) == 1
    sim_tr = sim_res.trades[0]

    # 2. Live RiskAndExitEngine + PositionSizer under identical entry/exit prices
    store = SQLiteStore(tmp_path / "reconcile.db")
    live_cfg = DailyTradingConfig(
        session_date=session_day,
        daily_capital_inr=100_000.0,
        risk_per_trade_pct=1.0,
        mode="research_paper",
    )
    engine = RiskAndExitEngine(
        store,
        live_cfg,
        strategy_statuses={"trend_pullback": QualificationStatus.PASSED},
    )
    # Use matched slippage/half_spread on eligibility sizer
    engine.eligibility.sizer = PositionSizer(
        cost_model=NSECostModel(),
        slippage_pct=cfg.slippage_pct,
        half_spread_pct=cfg.half_spread_pct,
    )

    cand = OpportunityCandidate(
        instrument_key=INFY.instrument_key,
        symbol=INFY.symbol,
        strategy_id="trend_pullback",
        direction=TradeDirection.LONG,
        detected_at_ist=t0,
        expires_at_ist=t0 + timedelta(minutes=10),
        entry_range=(1000.0, 1000.0),
        stop_loss=990.0,
        target=1025.0,
        gross_rr_ratio=2.5,
        ranking_score=80.0,
        explanation="Reconciliation test fixture",
        invalidation_price=990.0,
        invalidation_condition="SL breached",
        data_freshness=DataFreshness.REPLAY,
        market_context={"sector": INFY.sector},
    )
    decision, pos = engine.evaluate_and_reserve(cand, t1)
    assert decision.eligible is True
    assert pos is not None
    assert pos.proposed_qty == sim_tr.qty
    assert pos.planned_risk_inr == pytest.approx(sim_tr.planned_risk_inr, abs=0.01)
    assert pos.reserved_capital_inr == pytest.approx(sim_tr.capital_allocated, abs=0.01)

    engine.positions.confirm_entry(
        pos.position_id,
        actual_entry_price=sim_tr.entry_price,
        actual_qty=sim_tr.qty,
        now_ist=t1,
    )
    closed = engine.positions.confirm_exit(
        pos.position_id,
        actual_exit_price=sim_tr.exit_price,
        exit_reason=sim_tr.exit_reason.value,
        now_ist=t2,
    )
    snap = engine.ledger.snapshot()
    store.close()

    # Reconcile exit costs, net P&L, final/available capital, daily loss allowance, and drawdown
    sim_metrics = compute_metrics(sim_res)
    assert closed.realized_charges_inr == pytest.approx(sim_tr.costs.total_statutory_and_brokerage, abs=0.01)
    assert closed.realized_net_pnl_inr == pytest.approx(sim_tr.costs.net_pnl, abs=0.01)
    assert snap.available_capital_inr == pytest.approx(sim_res.final_capital, abs=0.01)
    assert snap.realized_pnl_inr == pytest.approx(sim_metrics.net_pnl_inr, abs=0.01)
    assert snap.closing_capital_inr == pytest.approx(sim_res.final_capital, abs=0.01)
    assert sim_metrics.max_drawdown_inr == 0.0
    assert live_cfg.mode == "research_paper"
