"""Tests for NSE calendar, IST timestamps, and Upstox daily token expiry."""

from datetime import date, datetime
from pathlib import Path

from pydantic import SecretStr

from nse_assistant.auth.token_store import (
    CachedToken,
    UpstoxAuthManager,
    compute_upstox_expiry_ist,
)
from nse_assistant.config import Settings
from nse_assistant.market.calendar import NSECalendar
from nse_assistant.models import IST, MarketSessionState


def test_nse_calendar_session_phases():
    cal = NSECalendar()
    # Friday 2026-11-27 (not a holiday)
    assert cal.session_state(datetime(2026, 11, 27, 9, 5, tzinfo=IST)) == MarketSessionState.PRE_MARKET
    assert cal.session_state(datetime(2026, 11, 27, 9, 15, tzinfo=IST)) == MarketSessionState.OPEN
    assert cal.session_state(datetime(2026, 11, 27, 15, 29, tzinfo=IST)) == MarketSessionState.OPEN
    assert cal.session_state(datetime(2026, 11, 27, 15, 30, tzinfo=IST)) == MarketSessionState.POST_MARKET
    assert cal.session_state(datetime(2026, 11, 27, 16, 1, tzinfo=IST)) == MarketSessionState.CLOSED

    # Weekend
    assert cal.session_state(datetime(2026, 11, 28, 11, 0, tzinfo=IST)) == MarketSessionState.WEEKEND

    # NSE Holiday (Republic Day & Gandhi Jayanti)
    assert cal.session_state(datetime(2026, 1, 26, 11, 0, tzinfo=IST)) == MarketSessionState.HOLIDAY
    assert cal.session_state(datetime(2026, 10, 2, 11, 0, tzinfo=IST)) == MarketSessionState.HOLIDAY
    assert cal.previous_trading_day(date(2026, 1, 27)) == date(2026, 1, 23)


def test_upstox_daily_token_expiry(tmp_path: Path):
    # Issued at 08:50 IST -> expires next day 03:30 IST
    issued = datetime(2026, 11, 27, 8, 50, tzinfo=IST)
    exp = compute_upstox_expiry_ist(issued)
    assert exp == datetime(2026, 11, 28, 3, 30, tzinfo=IST)

    # Issued at 02:00 IST -> expires same day 03:30 IST
    early = datetime(2026, 11, 27, 2, 0, tzinfo=IST)
    assert compute_upstox_expiry_ist(early) == datetime(2026, 11, 27, 3, 30, tzinfo=IST)

    settings = Settings(
        UPSTOX_ACCESS_TOKEN=SecretStr(""),
        token_cache_path=tmp_path / "token.json",
    )
    mgr = UpstoxAuthManager(settings)
    mgr.save_token(
        CachedToken(
            access_token="secret-tok",
            created_at_ist=issued,
            expires_at_ist=exp,
        )
    )
    assert mgr.get_valid_access_token(now=datetime(2026, 11, 27, 14, 0, tzinfo=IST)) == "secret-tok"
    assert mgr.get_valid_access_token(now=datetime(2026, 11, 28, 3, 31, tzinfo=IST)) is None
