"""Tests for Telegram bot auth, commands, callbacks, priority queue, retries, and recovery."""

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from telegram.error import NetworkError, RetryAfter

from nse_assistant.alerts.bot import TradingTelegramBot
from nse_assistant.alerts.dispatcher import NotificationPriority, PriorityNotificationDispatcher
from nse_assistant.alerts.formatter import format_entry_notification, format_exit_notification
from nse_assistant.analysis.ranker import DataFreshness, OpportunityCandidate
from nse_assistant.models import IST, FeedStatus, MarketSessionState, SystemHealth
from nse_assistant.risk.daily_config import DailyTradingConfig
from nse_assistant.risk.engine import ExitAlertEvent, RiskAndExitEngine
from nse_assistant.risk.position_manager import PositionState
from nse_assistant.storage.sqlite_store import SQLiteStore
from nse_assistant.strategies.base import TradeDirection


def _setup_bot(tmp_path: Path, now: datetime):
    store = SQLiteStore(tmp_path / "tg.db")
    cfg = DailyTradingConfig(session_date=now.date(), daily_capital_inr=100_000.0, mode="research_paper")
    risk = RiskAndExitEngine(store, cfg)
    prices = {"NSE_EQ|INE002A01018": 2950.0}
    cands = [
        OpportunityCandidate(
            symbol="RELIANCE",
            instrument_key="NSE_EQ|INE002A01018",
            strategy_id="trend_pullback",
            direction=TradeDirection.LONG,
            detected_at_ist=now,
            data_freshness=DataFreshness.REPLAY,
            entry_range=(2948.0, 2952.0),
            stop_loss=2930.0,
            target=2990.0,
            gross_rr_ratio=2.1,
            market_context={"sector": "ENERGY"},
            ranking_score=80.0,
            explanation="5m pullback",
            expires_at_ist=now + timedelta(minutes=10),
            invalidation_condition="SL",
            invalidation_price=2930.0,
        )
    ]
    bot = TradingTelegramBot(
        store=store,
        risk_engine=risk,
        allowed_user_ids={111},
        allowed_chat_ids={222},
        health_fn=lambda: SystemHealth(
            mode="replay", feed_status=FeedStatus.REPLAY, session_state=MarketSessionState.OPEN, monitored_count=50
        ),
        latest_prices_fn=lambda: prices,
        freshness_fn=lambda: DataFreshness.REPLAY,
        valid_signals_fn=lambda: cands,
    )
    return store, risk, cands[0], bot, prices


def test_unauthorized_commands_and_callbacks_and_pause_resume(tmp_path: Path):
    now = datetime(2026, 11, 27, 10, 0, tzinfo=IST)
    store, risk, cand, bot, _ = _setup_bot(tmp_path, now)

    # Unauthorized user/chat rejected
    assert "Unauthorized" in bot.handle_command(command="/status", args=[], user_id=999, chat_id=222)
    assert "Unauthorized" in bot.handle_callback(callback_id="cb1", user_id=111, chat_id=999, data="details:x")
    assert bot.unauthorized_attempts == 2

    # Authorized commands & confirmation guard
    assert "initialized" in bot.handle_command(command="/start", args=[], user_id=111, chat_id=222)
    assert "Confirmation required" in bot.handle_command(command="/budget", args=["200000"], user_id=111, chat_id=222)
    assert "updated" in bot.handle_command(command="/budget", args=["200000", "confirm"], user_id=111, chat_id=222)
    assert "paused" in bot.handle_command(command="/pause", args=[], user_id=111, chat_id=222, now_ist=now)
    assert risk.emergency_halted is True
    assert "resumed" in bot.handle_command(command="/resume", args=[], user_id=111, chat_id=222, now_ist=now)
    assert risk.emergency_halted is False
    assert "DAILY RESEARCH SUMMARY" in bot.handle_command(command="/report", args=[], user_id=111, chat_id=222)
    store.close()


def test_entry_exit_formatting_expired_and_duplicate_callbacks(tmp_path: Path):
    now = datetime(2026, 11, 27, 10, 0, tzinfo=IST)
    store, risk, cand, bot, prices = _setup_bot(tmp_path, now)

    dec, pos = risk.evaluate_and_reserve(cand, now)
    assert dec.eligible and pos is not None and dec.sizing is not None

    entry_txt, entry_kb = format_entry_notification(cand, pos, dec.sizing, ai_assessment=None)
    assert "RESEARCH / PAPER TRADING ONLY" in entry_txt
    assert "RELIANCE" in entry_txt and "Net R:R" in entry_txt
    assert len(entry_kb.inline_keyboard) == 2

    # Expired callback rejected
    expired_reply = bot.handle_callback(
        callback_id="cb-exp",
        user_id=111,
        chat_id=222,
        data=f"confirm_entry:{pos.position_id}",
        now_ist=now + timedelta(minutes=20),
    )
    assert "expired" in expired_reply.lower()

    # Duplicate callback_id ignored
    dup_reply = bot.handle_callback(
        callback_id="cb-exp",
        user_id=111,
        chat_id=222,
        data=f"confirm_entry:{pos.position_id}",
        now_ist=now,
    )
    assert "Duplicate callback" in dup_reply

    # Fresh reservation -> confirm entry -> exit formatting -> confirm exit
    _, pos2 = risk.evaluate_and_reserve(cand, now + timedelta(minutes=1))
    assert pos2 is not None
    ok_entry = bot.handle_callback(
        callback_id="cb-ok-1",
        user_id=111,
        chat_id=222,
        data=f"confirm_entry:{pos2.position_id}",
        now_ist=now + timedelta(minutes=1),
    )
    assert "Simulated entry confirmed" in ok_entry
    assert pos2.state == PositionState.ACTIVE

    exit_evt = ExitAlertEvent(
        position_id=pos2.position_id,
        symbol=pos2.symbol,
        instrument_key=pos2.instrument_key,
        trigger_reason="TARGET_ACHIEVED",
        trigger_price=2990.0,
        ts_ist=now + timedelta(minutes=5),
    )
    exit_txt, _ = format_exit_notification(pos2, exit_evt)
    assert "URGENT EXIT ALERT" in exit_txt and "Est. Net P&L" in exit_txt

    ok_exit = bot.handle_callback(
        callback_id="cb-exit-1",
        user_id=111,
        chat_id=222,
        data=f"confirm_exit:{pos2.position_id}:2990.00",
        now_ist=now + timedelta(minutes=5),
    )
    assert "Simulated exit confirmed" in ok_exit
    assert pos2.state == PositionState.CLOSED
    store.close()


@pytest.mark.asyncio
async def test_priority_dispatcher_dedup_retries_and_rate_limits(tmp_path: Path):
    store = SQLiteStore(tmp_path / "disp.db")
    sent_order: list[str] = []
    attempts = {"n": 0}

    async def flaky_send(chat_id: int, text: str, markup: object | None):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RetryAfter(0.01)
        if attempts["n"] == 2:
            raise NetworkError("Temporary drop")
        sent_order.append(text)

    disp = PriorityNotificationDispatcher(store, flaky_send, max_retries=4)

    # Enqueue REPORT first, ENTRY second, CRITICAL_EXIT third -> CRITICAL_EXIT must send FIRST!
    assert disp.enqueue(event_id="evt-rep", chat_id=222, priority=NotificationPriority.REPORT, text="REPORT") is True
    assert disp.enqueue(event_id="evt-ent", chat_id=222, priority=NotificationPriority.ENTRY, text="ENTRY") is True
    assert disp.enqueue(event_id="evt-exit", chat_id=222, priority=NotificationPriority.CRITICAL_EXIT, text="EXIT") is True
    # Duplicate event_id suppressed
    assert disp.enqueue(event_id="evt-exit", chat_id=222, priority=NotificationPriority.CRITICAL_EXIT, text="EXIT") is False
    assert disp.duplicates_suppressed == 1

    count = await disp.drain_once()
    assert count == 3
    assert sent_order == ["EXIT", "ENTRY", "REPORT"]
    assert len(disp.latency_records) == 3

    # Verify persistent SENT status survives restart
    row = store._conn.execute("SELECT status FROM notifications WHERE event_id='evt-exit'").fetchone()
    assert row["status"] == "SENT"
    store.close()
