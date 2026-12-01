"""Phase 6 end-to-end 50-stock offline simulation with mocked Hydrogen Low & Telegram dispatch."""

import json
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from nse_assistant.ai.antigravity_provider import AntigravityCLIProvider, AntigravityConfig
from nse_assistant.ai.coordinator import EventDrivenIntelligenceCoordinator
from nse_assistant.ai.schemas import HydrogenAssessment, MarketIntelligenceInput
from nse_assistant.alerts.bot import TradingTelegramBot
from nse_assistant.alerts.dispatcher import NotificationPriority, PriorityNotificationDispatcher
from nse_assistant.alerts.formatter import format_entry_notification, format_exit_notification
from nse_assistant.analysis.ranker import DataFreshness, OpportunityCandidate
from nse_assistant.backtest.validation import QualificationStatus
from nse_assistant.market.aggregator import CandleAggregator
from nse_assistant.market.replay import generate_synthetic_session_ticks
from nse_assistant.market.universe import default_fallback_universe
from nse_assistant.models import IST, FeedStatus, MarketSessionState, SystemHealth
from nse_assistant.risk.daily_config import DailyTradingConfig
from nse_assistant.risk.engine import RiskAndExitEngine
from nse_assistant.risk.position_manager import PositionState
from nse_assistant.storage.sqlite_store import SQLiteStore
from nse_assistant.strategies.base import TradeDirection


@pytest.mark.asyncio
async def test_phase6_50_stock_full_interactive_simulation(tmp_path: Path):
    instruments = default_fallback_universe()
    ticks = generate_synthetic_session_ticks(instruments, minutes=15, ticks_per_minute=2)
    agg = CandleAggregator()
    store = SQLiteStore(tmp_path / "p6_e2e.db")
    day = ticks[0].timestamp_ist.date()

    risk = RiskAndExitEngine(
        store, DailyTradingConfig(session_date=day, daily_capital_inr=100_000.0, mode="research_paper")
    )
    provider = AntigravityCLIProvider(AntigravityConfig(model="gemini-4-hydrogen-low", cooldown_sec=0.0))
    coord = EventDrivenIntelligenceCoordinator(provider)

    dispatched_messages: list[str] = []

    async def mock_tg_send(chat_id: int, text: str, markup: object | None):
        dispatched_messages.append(text)

    dispatcher = PriorityNotificationDispatcher(store, mock_tg_send)
    latest_prices: dict[str, float] = {}
    for tk in ticks:
        latest_prices[tk.instrument_key] = tk.ltp
        agg.process_tick(tk)
        risk.monitor_positions(latest_prices, tk.timestamp_ist)

    ts = ticks[-1].timestamp_ist
    px = latest_prices[instruments[0].instrument_key]
    cand = OpportunityCandidate(
        symbol=instruments[0].symbol,
        instrument_key=instruments[0].instrument_key,
        strategy_id="trend_pullback",
        direction=TradeDirection.LONG,
        detected_at_ist=ts,
        data_freshness=DataFreshness.REPLAY,
        entry_range=(px - 0.5, px + 0.5),
        stop_loss=round(px * 0.99, 2),
        target=round(px * 1.02, 2),
        gross_rr_ratio=2.0,
        market_context={"sector": instruments[0].sector},
        ranking_score=80.0,
        explanation="5m trend pullback",
        expires_at_ist=ts + timedelta(minutes=15),
        invalidation_condition="SL",
        invalidation_price=round(px * 0.99, 2),
    )

    dec, pos = risk.evaluate_and_reserve(cand, ts)
    assert dec.eligible and pos is not None and dec.sizing is not None

    snap = MarketIntelligenceInput(
        snapshot_id="p6-snap-1",
        candidate_id="p6-cand-1",
        symbol=cand.symbol,
        instrument_key=cand.instrument_key,
        market_timestamp_ist=ts,
        data_freshness=DataFreshness.REPLAY,
        strategy_id=cand.strategy_id,
        strategy_qualification=QualificationStatus.BLOCKED,
        entry_range=cand.entry_range,
        stop_loss=cand.stop_loss,
        target=cand.target,
        estimated_charges_inr=dec.sizing.estimated_charges_inr,
        net_rr_ratio=dec.sizing.net_rr_ratio,
        risk_eligible=True,
    )
    mock_ai = HydrogenAssessment(
        candidate_id="p6-cand-1",
        snapshot_id="p6-snap-1",
        assessed_at_ist=ts,
        assessment="SUPPORT",
        relative_rank=1,
        explanation="Mocked Hydrogen Low research support.",
    )

    with patch.object(provider, "assess_candidate", new=AsyncMock(return_value=(mock_ai, None))):
        coord_dec = await coord.evaluate_shortlist(
            snapshot=snap,
            candidate=cand,
            latest_price=px,
            current_freshness=DataFreshness.REPLAY,
            available_capital_inr=risk.ledger.available_capital_inr + pos.reserved_capital_inr,
            required_capital_inr=dec.sizing.capital_required_inr,
            now_ist=ts,
        )
    assert coord_dec.revalidated_safe is True

    # Dispatch entry notification
    entry_txt, entry_kb = format_entry_notification(cand, pos, dec.sizing, coord_dec.ai_assessment)
    dispatcher.enqueue(
        event_id=f"entry:{pos.position_id}",
        chat_id=222,
        priority=NotificationPriority.ENTRY,
        text=entry_txt,
        reply_markup=entry_kb,
        detected_at_ist=ts,
    )
    await dispatcher.drain_once()

    bot = TradingTelegramBot(
        store=store,
        risk_engine=risk,
        allowed_user_ids={111},
        allowed_chat_ids={222},
        health_fn=lambda: SystemHealth(
            mode="replay", feed_status=FeedStatus.REPLAY, session_state=MarketSessionState.OPEN, monitored_count=50
        ),
        latest_prices_fn=lambda: latest_prices,
        freshness_fn=lambda: DataFreshness.REPLAY,
        valid_signals_fn=lambda: [cand],
        ai_provider=provider,
    )

    # User confirms simulated entry via Telegram callback
    bot.handle_callback(
        callback_id="p6-cb-entry",
        user_id=111,
        chat_id=222,
        data=f"confirm_entry:{pos.position_id}",
        now_ist=ts,
    )
    assert pos.state == PositionState.ACTIVE

    # Target hit -> AI-independent urgent exit notification -> user confirms simulated exit
    latest_prices[cand.instrument_key] = cand.target + 1.0
    exits = risk.monitor_positions(latest_prices, ts + timedelta(minutes=3))
    assert len(exits) == 1
    exit_txt, exit_kb = format_exit_notification(pos, exits[0])
    dispatcher.enqueue(
        event_id=f"exit:{pos.position_id}",
        chat_id=222,
        priority=NotificationPriority.CRITICAL_EXIT,
        text=exit_txt,
        reply_markup=exit_kb,
        detected_at_ist=ts + timedelta(minutes=3),
    )
    await dispatcher.drain_once()

    bot.handle_callback(
        callback_id="p6-cb-exit",
        user_id=111,
        chat_id=222,
        data=f"confirm_exit:{pos.position_id}:{cand.target + 1.0:.2f}",
        now_ist=ts + timedelta(minutes=3),
    )
    assert pos.state == PositionState.CLOSED
    assert risk.ledger.verify_invariant() is True

    report_out = {
        "messages_dispatched": len(dispatched_messages),
        "sample_entry_notification": entry_txt,
        "sample_exit_notification": exit_txt,
        "latency_records": [r.model_dump(mode="json") for r in dispatcher.latency_records],
    }
    Path("reports").mkdir(exist_ok=True)
    Path("reports/phase6_notification_metrics.json").write_text(
        json.dumps(report_out, indent=2), encoding="utf-8"
    )
    store.close()
