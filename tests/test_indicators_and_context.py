"""Tests for TA-Lib indicators, VWAP, warm-up, incomplete-bar rejection, and market context."""

from datetime import datetime, timedelta

import numpy as np
import pytest
import talib

from nse_assistant.analysis.context import (
    NIFTY50_INDEX_KEY,
    MarketContextEngine,
    MarketRegime,
)
from nse_assistant.analysis.indicators import ALL_TALIB_PATTERNS, IndicatorConfig, TechnicalAnalyzer
from nse_assistant.models import IST, CandleBar, InstrumentInfo, Timeframe


def _make_bars(
    key: str,
    tf: Timeframe,
    closes: list[float],
    volumes: list[int] | None = None,
    start: datetime | None = None,
) -> list[CandleBar]:
    t0 = start or datetime(2026, 11, 27, 9, 15, tzinfo=IST)
    bars: list[CandleBar] = []
    for i, c in enumerate(closes):
        v = volumes[i] if volumes else 1000
        bars.append(
            CandleBar(
                instrument_key=key,
                timeframe=tf,
                ts_ist=t0 + timedelta(minutes=i * tf.minutes),
                open=round(c - 0.5, 2),
                high=round(c + 1.5, 2),
                low=round(c - 1.5, 2),
                close=c,
                volume=v,
                tick_count=5,
                is_complete=True,
            )
        )
    return bars


def test_indicators_match_talib_reference_and_vwap():
    assert len(ALL_TALIB_PATTERNS) == 61
    cfg = IndicatorConfig(min_warmup_bars=30)
    analyzer = TechnicalAnalyzer(cfg)
    closes = [100.0 + i * 0.8 + (1.2 if i % 3 == 0 else -0.4) for i in range(60)]
    bars = _make_bars("NSE_EQ|TEST", Timeframe.M5, closes)
    snap = analyzer.preload_bars(bars)
    assert snap is not None
    assert snap.is_warmed_up is True

    np_c = np.array(closes, dtype=np.float64)
    np_h = np.array([b.high for b in bars], dtype=np.float64)
    np_l = np.array([b.low for b in bars], dtype=np.float64)
    assert snap.rsi == pytest.approx(float(talib.RSI(np_c, timeperiod=14)[-1]), rel=1e-6)
    assert snap.ema_mid == pytest.approx(float(talib.EMA(np_c, timeperiod=20)[-1]), rel=1e-6)
    assert snap.atr == pytest.approx(float(talib.ATR(np_h, np_l, np_c, timeperiod=14)[-1]), rel=1e-6)

    # Exact intraday VWAP check
    expected_vwap = sum(((b.high + b.low + b.close) / 3.0) * b.volume for b in bars) / sum(
        b.volume for b in bars
    )
    assert snap.vwap == pytest.approx(expected_vwap, rel=1e-6)


def test_incomplete_bar_rejected_and_insufficient_warmup_handled():
    analyzer = TechnicalAnalyzer(IndicatorConfig(min_warmup_bars=50))
    bars = _make_bars("NSE_EQ|TEST", Timeframe.M5, [100.0 + i for i in range(10)])
    snap = analyzer.preload_bars(bars)
    assert snap is not None
    assert snap.is_warmed_up is False
    assert snap.macd is None
    assert snap.ema_slow is None

    incomplete = CandleBar(
        instrument_key="NSE_EQ|TEST",
        timeframe=Timeframe.M5,
        ts_ist=datetime(2026, 11, 27, 10, 10, tzinfo=IST),
        open=110.0,
        high=112.0,
        low=109.0,
        close=111.0,
        volume=500,
        is_complete=False,
    )
    with pytest.raises(ValueError):
        analyzer.update(incomplete)


def test_market_context_distinguishes_missing_nifty_and_regimes():
    analyzer = TechnicalAnalyzer(IndicatorConfig(min_warmup_bars=30))
    inst = InstrumentInfo(symbol="RELIANCE", instrument_key="NSE_EQ|INE002A01018", sector="ENERGY")
    # Uptrending bars for RELIANCE
    bars = _make_bars("NSE_EQ|INE002A01018", Timeframe.M5, [1000.0 + i * 2.5 for i in range(55)])
    analyzer.preload_bars(bars)

    ctx_engine = MarketContextEngine(analyzer)
    mkt_no_nifty = ctx_engine.build_market_context([inst])
    assert mkt_no_nifty.nifty_data_verified is False
    assert mkt_no_nifty.nifty_direction == "UNAVAILABLE"
    assert mkt_no_nifty.regime in (MarketRegime.TRENDING_BULLISH, MarketRegime.RANGING)

    # Now add Nifty 50 index bars
    nifty_bars = _make_bars(NIFTY50_INDEX_KEY, Timeframe.M5, [24000.0 + i * 10.0 for i in range(55)])
    analyzer.preload_bars(nifty_bars)
    mkt_with_nifty = ctx_engine.build_market_context([inst])
    assert mkt_with_nifty.nifty_data_verified is True
    assert mkt_with_nifty.nifty_direction == "BULLISH"
    sctx = ctx_engine.build_stock_context(inst, mkt_with_nifty)
    assert sctx.relative_strength_vs_nifty is not None
