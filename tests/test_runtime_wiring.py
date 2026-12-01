"""Integration audit test verifying MarketMonitorEngine wires Phases 1-6 together."""

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from nse_assistant.alerts.bot import TradingTelegramBot
from nse_assistant.alerts.dispatcher import PriorityNotificationDispatcher
from nse_assistant.analysis.ranker import DataFreshness, OpportunityCandidate
from nse_assistant.config import Settings
from nse_assistant.engine import MarketMonitorEngine
from nse_assistant.models import IST, TickEvent
from nse_assistant.risk.position_manager import PositionState
from nse_assistant.strategies.base import TradeDirection


@pytest.mark.asyncio
async def test_market_monitor_engine_wires_risk_notifier_and_bot(tmp_path: Path):
    settings = Settings(
        db_path=tmp_path / "wired.db",
        mode="replay",
        telegram_allowed_user_ids="111",
        telegram_allowed_chat_ids="222",
    )
    engine = MarketMonitorEngine(settings)
    engine.initialize(sync_universe=False)
    assert engine.risk_engine is not None
    assert engine.ai_provider is not None
    assert engine.ai_queue is not None

    sent: list[str] = []

    async def _mock_send(chat_id: int, text: str, markup: object | None):
        sent.append(text)

    engine.notifier = PriorityNotificationDispatcher(engine.store, _mock_send)
    bot = TradingTelegramBot(
        store=engine.store,
        risk_engine=engine.risk_engine,
        allowed_user_ids=settings.parsed_allowed_user_ids(),
        allowed_chat_ids=settings.parsed_allowed_chat_ids(),
        health_fn=engine.snapshot_health,
        latest_prices_fn=lambda: engine._latest_prices,
        freshness_fn=lambda: DataFreshness.REPLAY,
        valid_signals_fn=lambda: engine.analysis.last_candidates,
        ai_provider=engine.ai_provider,
    )

    key = engine.instruments[0].instrument_key
    ts = datetime(2026, 11, 27, 10, 0, tzinfo=IST)
    engine.ingest_tick(TickEvent(instrument_key=key, ltp=1000.0, volume_delta=10, timestamp_ist=ts))

    # Simulate a qualified candidate entering RiskAndExitEngine -> Confirm via Bot -> Target Hit Exit
    cand = OpportunityCandidate(
        symbol=engine.instruments[0].symbol,
        instrument_key=key,
        strategy_id="trend_pullback",
        direction=TradeDirection.LONG,
        detected_at_ist=ts,
        data_freshness=DataFreshness.REPLAY,
        entry_range=(999.0, 1001.0),
        stop_loss=990.0,
        target=1020.0,
        gross_rr_ratio=2.0,
        market_context={"sector": engine.instruments[0].sector},
        ranking_score=80.0,
        explanation="Wired test",
        expires_at_ist=ts + timedelta(minutes=10),
        invalidation_condition="SL",
        invalidation_price=990.0,
    )
    dec, pos = engine.risk_engine.evaluate_and_reserve(cand, ts)
    assert dec.eligible and pos is not None

    bot.handle_callback(
        callback_id="wired-cb-1",
        user_id=111,
        chat_id=222,
        data=f"confirm_entry:{pos.position_id}",
        now_ist=ts,
    )
    assert pos.state == PositionState.ACTIVE

    # Target-hit tick flows through engine.ingest_tick -> risk_engine -> notifier!
    engine.ingest_tick(
        TickEvent(
            instrument_key=key,
            ltp=1021.0,
            volume_delta=10,
            timestamp_ist=ts + timedelta(minutes=1),
        )
    )
    await engine.notifier.drain_once()
    assert len(sent) == 1
    assert "URGENT EXIT ALERT" in sent[0]
    engine.shutdown()
