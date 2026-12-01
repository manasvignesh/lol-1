"""Tests for RiskAndExitEngine, position lifecycle, lockouts, and restart recovery."""

from datetime import date, datetime, timedelta
from pathlib import Path

from nse_assistant.analysis.ranker import DataFreshness, OpportunityCandidate
from nse_assistant.backtest.validation import QualificationStatus
from nse_assistant.models import IST
from nse_assistant.risk.daily_config import DailyTradingConfig
from nse_assistant.risk.engine import RiskAndExitEngine
from nse_assistant.risk.position_manager import PositionState
from nse_assistant.storage.sqlite_store import SQLiteStore
from nse_assistant.strategies.base import TradeDirection


def _cand(
    symbol: str,
    key: str,
    sector: str,
    ts: datetime,
    *,
    entry: float = 1000.0,
    sl: float = 985.0,
    tgt: float = 1035.0,
    freshness: DataFreshness = DataFreshness.REPLAY,
    strategy_id: str = "trend_pullback",
) -> OpportunityCandidate:
    return OpportunityCandidate(
        symbol=symbol,
        instrument_key=key,
        strategy_id=strategy_id,
        direction=TradeDirection.LONG,
        detected_at_ist=ts,
        data_freshness=freshness,
        entry_range=(entry - 0.5, entry + 0.5),
        stop_loss=sl,
        target=tgt,
        gross_rr_ratio=2.33,
        market_context={"sector": sector},
        ranking_score=80.0,
        explanation="Test candidate",
        expires_at_ist=ts + timedelta(minutes=15),
        invalidation_condition="SL hit",
        invalidation_price=sl,
    )


def test_blocked_strategy_and_stale_data_and_sector_limits(tmp_path: Path):
    day = date(2026, 11, 27)
    t0 = datetime(2026, 11, 27, 10, 0, tzinfo=IST)
    store = SQLiteStore(tmp_path / "risk1.db")

    # 1. BLOCKED strategy rejected in real_money_alert mode
    cfg_live = DailyTradingConfig(session_date=day, mode="real_money_alert")
    eng_live = RiskAndExitEngine(store, cfg_live, {"trend_pullback": QualificationStatus.BLOCKED})
    dec, pos = eng_live.evaluate_and_reserve(_cand("RELIANCE", "NSE_EQ|1", "ENERGY", t0), t0)
    assert dec.eligible is False
    assert pos is None
    assert any("BLOCKED" in r for r in dec.rejection_reasons)

    # 2. Research mode permits BLOCKED strategy ONLY as RESEARCH_SIMULATION
    cfg_res = DailyTradingConfig(
        session_date=day,
        daily_capital_inr=200_000.0,
        max_sector_positions=1,
        mode="research_paper",
    )
    eng = RiskAndExitEngine(store, cfg_res, {"trend_pullback": QualificationStatus.BLOCKED})

    # Stale data rejected even in research mode
    dec_stale, _ = eng.evaluate_and_reserve(
        _cand("RELIANCE", "NSE_EQ|1", "ENERGY", t0, freshness=DataFreshness.STALE), t0
    )
    assert dec_stale.eligible is False

    # First ENERGY stock approved & reserved
    dec1, pos1 = eng.evaluate_and_reserve(_cand("RELIANCE", "NSE_EQ|1", "ENERGY", t0), t0)
    assert dec1.eligible is True
    assert dec1.signal_tier == "RESEARCH_SIMULATION"
    assert pos1 is not None

    # Second ENERGY stock rejected by sector exposure limit (max_sector_positions=1)
    dec2, pos2 = eng.evaluate_and_reserve(_cand("ONGC", "NSE_EQ|2", "ENERGY", t0), t0)
    assert dec2.eligible is False
    assert pos2 is None
    assert any("Sector" in r for r in dec2.rejection_reasons)
    assert eng.ledger.verify_invariant() is True
    store.close()


def test_partial_fill_price_change_duplicate_confirm_and_restart_recovery(tmp_path: Path):
    day = date(2026, 11, 27)
    t0 = datetime(2026, 11, 27, 10, 0, tzinfo=IST)
    db_file = tmp_path / "recover.db"
    store = SQLiteStore(db_file)

    cfg = DailyTradingConfig(session_date=day, daily_capital_inr=100_000.0, risk_per_trade_pct=1.0)
    eng = RiskAndExitEngine(store, cfg)

    dec, pos = eng.evaluate_and_reserve(_cand("INFY", "NSE_EQ|INFY", "IT", t0, entry=1000.0), t0)
    assert dec.eligible is True and pos is not None
    assert eng.ledger.reserved_capital_inr == pos.reserved_capital_inr

    # Partial fill at changed entry price (1005.0, half qty)
    actual_qty = max(1, pos.proposed_qty // 2)
    confirmed = eng.positions.confirm_entry(
        pos.position_id, actual_entry_price=1005.0, actual_qty=actual_qty, now_ist=t0 + timedelta(seconds=10)
    )
    assert confirmed.state == PositionState.ACTIVE
    assert confirmed.confirmed_qty == actual_qty
    assert eng.ledger.reserved_capital_inr == 0.0
    assert eng.ledger.deployed_capital_inr == round(actual_qty * 1005.0, 2)
    assert eng.ledger.verify_invariant() is True

    # Duplicate entry confirmation is idempotent
    dup = eng.positions.confirm_entry(
        pos.position_id, actual_entry_price=1005.0, actual_qty=actual_qty, now_ist=t0 + timedelta(seconds=15)
    )
    assert dup.deployed_capital_inr == confirmed.deployed_capital_inr
    store.close()

    # Restart recovery from SQLite WAL
    store2 = SQLiteStore(db_file)
    eng2 = RiskAndExitEngine(store2, cfg)
    assert len(eng2.positions.active_positions()) == 1
    assert eng2.ledger.deployed_capital_inr == round(actual_qty * 1005.0, 2)
    assert eng2.ledger.verify_invariant() is True

    # AI-independent exit monitoring: gap down through SL + EOD
    exits = eng2.monitor_positions({"NSE_EQ|INFY": 970.0}, now_ist=t0 + timedelta(minutes=5))
    assert len(exits) == 1
    assert exits[0].trigger_reason == "STOP_LOSS_OR_TRAILING_SL"
    eng2.positions.confirm_exit(
        pos.position_id, actual_exit_price=970.0, exit_reason="STOP_LOSS", now_ist=t0 + timedelta(minutes=5)
    )
    assert eng2.ledger.verify_invariant() is True
    store2.close()


def test_daily_loss_and_consecutive_loss_lockouts(tmp_path: Path):
    day = date(2026, 11, 27)
    t0 = datetime(2026, 11, 27, 10, 0, tzinfo=IST)
    store = SQLiteStore(tmp_path / "lockout.db")

    cfg = DailyTradingConfig(
        session_date=day,
        daily_capital_inr=100_000.0,
        risk_per_trade_pct=1.0,
        max_daily_loss_pct=2.0,  # Rs 2000 cap
        max_consecutive_losses=2,
        max_sector_positions=5,
    )
    eng = RiskAndExitEngine(store, cfg)

    # Record 2 consecutive losing trades -> triggers consecutive-loss lockout
    for idx, (sym, key) in enumerate([("TCS", "NSE_EQ|TCS"), ("WIPRO", "NSE_EQ|WIPRO")]):
        ts = t0 + timedelta(minutes=idx * 5)
        _, p = eng.evaluate_and_reserve(_cand(sym, key, "IT", ts), ts)
        assert p is not None
        eng.positions.confirm_entry(p.position_id, actual_entry_price=1000.0, actual_qty=p.proposed_qty, now_ist=ts)
        eng.positions.confirm_exit(p.position_id, actual_exit_price=980.0, exit_reason="SL", now_ist=ts + timedelta(minutes=2))

    dec_locked, _ = eng.evaluate_and_reserve(
        _cand("HCLTECH", "NSE_EQ|HCL", "IT", t0 + timedelta(minutes=20)), t0 + timedelta(minutes=20)
    )
    assert dec_locked.eligible is False
    assert any("Consecutive loss" in r for r in dec_locked.rejection_reasons)
    assert eng.ledger.verify_invariant() is True
    store.close()
