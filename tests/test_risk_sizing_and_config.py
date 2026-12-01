"""Tests for daily trading configuration and cost-aware whole-share position sizing."""

from datetime import date
from pathlib import Path

from nse_assistant.risk.daily_config import DailyConfigManager, DailyTradingConfig
from nse_assistant.risk.sizing import PositionSizer
from nse_assistant.storage.sqlite_store import SQLiteStore


def test_daily_config_persistence_and_safe_mid_session_update(tmp_path: Path):
    store = SQLiteStore(tmp_path / "cfg.db")
    mgr = DailyConfigManager(store)
    day = date(2026, 11, 27)
    cfg = DailyTradingConfig(
        session_date=day,
        daily_capital_inr=150_000.0,
        risk_per_trade_pct=1.0,
        max_daily_loss_pct=3.0,
    )
    mgr.save(cfg)

    loaded = mgr.load(day)
    assert loaded is not None
    assert loaded.daily_capital_inr == 150_000.0
    assert loaded.effective_max_daily_loss_inr() == 4500.0

    updated = mgr.update_mid_session(day, max_daily_trades=4, max_simultaneous_positions=2)
    assert updated.max_daily_trades == 4
    assert updated.max_simultaneous_positions == 2
    assert updated.daily_capital_inr == 150_000.0
    store.close()


def test_position_sizing_small_large_zero_and_cost_aware():
    sizer = PositionSizer(slippage_pct=0.05, half_spread_pct=0.025)
    day = date(2026, 11, 27)

    # 1. Very small budget -> zero affordable shares
    res_tiny = sizer.calculate_size(
        trade_date=day,
        available_capital_inr=500.0,
        risk_budget_inr=100.0,
        entry_price=1500.0,
        stop_loss=1480.0,
        target=1540.0,
    )
    assert res_tiny.approved is False
    assert res_tiny.qty == 0

    # 2. Cost-aware sizing: tight risk budget must account for brokerage + STT + GST
    res_tight = sizer.calculate_size(
        trade_date=day,
        available_capital_inr=100_000.0,
        risk_budget_inr=150.0,
        entry_price=1000.0,
        stop_loss=990.0,
        target=1025.0,
    )
    assert res_tight.approved is True
    assert res_tight.qty >= 1
    assert res_tight.planned_risk_inr <= 150.0
    assert res_tight.estimated_charges_inr > 0

    # 3. Large budget -> bounded by risk budget & whole shares, zero leverage
    res_large = sizer.calculate_size(
        trade_date=day,
        available_capital_inr=1_000_000.0,
        risk_budget_inr=10_000.0,
        entry_price=2500.0,
        stop_loss=2450.0,
        target=2600.0,
    )
    assert res_large.approved is True
    assert res_large.capital_required_inr <= 1_000_000.0
    assert res_large.planned_risk_inr <= 10_000.0
