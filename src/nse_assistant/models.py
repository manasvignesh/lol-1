"""Core domain models for market data, candles, instruments, and system health."""

from datetime import datetime, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, field_validator

IST = ZoneInfo("Asia/Kolkata")


class Timeframe(StrEnum):
    """Supported intraday candlestick timeframes."""

    M1 = "1m"
    M5 = "5m"
    M15 = "15m"

    @property
    def minutes(self) -> int:
        return {"1m": 1, "5m": 5, "15m": 15}[self.value]


class MarketSessionState(StrEnum):
    """NSE equity market session phases."""

    HOLIDAY = "HOLIDAY"
    WEEKEND = "WEEKEND"
    PRE_MARKET = "PRE_MARKET"
    OPEN = "OPEN"
    POST_MARKET = "POST_MARKET"
    CLOSED = "CLOSED"


class InstrumentInfo(BaseModel):
    """Resolved NSE equity or index instrument."""

    symbol: str
    name: str = ""
    isin: str = ""
    instrument_key: str
    sector: str = "UNKNOWN"
    exchange: str = "NSE_EQ"


class TickEvent(BaseModel):
    """Normalized market tick in IST."""

    instrument_key: str
    ltp: float = Field(gt=0)
    volume_delta: int = Field(default=0, ge=0)
    cumulative_volume: int | None = Field(default=None, ge=0)
    timestamp_ist: datetime
    sequence_id: str = ""

    @field_validator("timestamp_ist")
    @classmethod
    def ensure_ist(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=IST)
        return value.astimezone(IST)


class CandleBar(BaseModel):
    """OHLCV candlestick bar aligned to IST timeframe boundaries."""

    instrument_key: str
    timeframe: Timeframe
    ts_ist: datetime
    open: float = Field(gt=0)
    high: float = Field(gt=0)
    low: float = Field(gt=0)
    close: float = Field(gt=0)
    volume: int = Field(default=0, ge=0)
    tick_count: int = Field(default=0, ge=0)
    is_complete: bool = True

    @field_validator("ts_ist")
    @classmethod
    def ensure_ist(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=IST)
        return value.astimezone(IST)

    @property
    def completed_at_ist(self) -> datetime:
        """Exact IST timestamp when this candle completes and becomes observable."""
        return self.ts_ist + timedelta(minutes=self.timeframe.minutes)


class FeedStatus(StrEnum):
    """Live or replay feed health state."""

    DISCONNECTED = "DISCONNECTED"
    CONNECTING = "CONNECTING"
    CONNECTED = "CONNECTED"
    STALE = "STALE"
    RECOVERING = "RECOVERING"
    REPLAY = "REPLAY"


class SystemHealth(BaseModel):
    """Snapshot of monitoring health for terminal display and persistence."""

    mode: str
    feed_status: FeedStatus
    session_state: MarketSessionState
    monitored_count: int = 0
    active_instruments: int = 0
    stale_instruments: int = 0
    ticks_received: int = 0
    ticks_per_sec: float = 0.0
    candles_emitted: int = 0
    duplicates_dropped: int = 0
    out_of_order_dropped: int = 0
    gaps_recovered: int = 0
    reconnect_count: int = 0
    last_tick_ist: datetime | None = None
    memory_mb: float = 0.0
    avg_tick_latency_ms: float = 0.0
    active_signals: int = 0
    qualified_signals: int = 0
    analysis_latency_ms: float = 0.0
