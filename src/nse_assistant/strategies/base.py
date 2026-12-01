"""Modular strategy interface and proposal contracts (unvalidated hypotheses)."""

from datetime import datetime
from enum import StrEnum
from typing import Protocol

from pydantic import BaseModel, Field

from nse_assistant.analysis.context import MarketContext, MarketRegime, StockContext
from nse_assistant.models import CandleBar


class TradeDirection(StrEnum):
    LONG = "LONG"
    SHORT = "SHORT"


class StrategyProposal(BaseModel):
    """Raw setup proposal emitted by a strategy before ranking and lifecycle gating."""

    instrument_key: str
    symbol: str
    strategy_id: str
    direction: TradeDirection
    detected_at_ist: datetime
    entry_low: float
    entry_high: float
    stop_loss: float
    target: float
    gross_rr_ratio: float = Field(gt=0)
    invalidation_price: float
    invalidation_condition: str
    expires_at_ist: datetime
    suitable_regimes: list[MarketRegime]
    supporting_indicators: dict[str, float | str | bool] = Field(default_factory=dict)
    candlestick_patterns: dict[str, int] = Field(default_factory=dict)
    explanation: str
    requires_completed_candle: bool = True


class Strategy(Protocol):
    """Independent, configurable strategy hypothesis interface."""

    strategy_id: str
    enabled: bool
    requires_completed_candle: bool
    suitable_regimes: tuple[MarketRegime, ...]

    def evaluate(
        self,
        stock_ctx: StockContext,
        market_ctx: MarketContext,
        completed_bars_1m: list[CandleBar],
    ) -> StrategyProposal | None: ...
