"""Independent tests for all 4 strategies, market regimes, and opportunity ranking."""

from datetime import datetime, timedelta

from nse_assistant.analysis.context import MarketContext, MarketRegime, StockContext
from nse_assistant.analysis.indicators import IndicatorSnapshot
from nse_assistant.analysis.ranker import DataFreshness, OpportunityRanker
from nse_assistant.models import IST, CandleBar, InstrumentInfo, Timeframe
from nse_assistant.strategies.base import TradeDirection
from nse_assistant.strategies.opening_range_breakout import OpeningRangeBreakoutStrategy
from nse_assistant.strategies.trend_pullback import TrendPullbackStrategy
from nse_assistant.strategies.volume_breakout import VolumeBreakoutStrategy
from nse_assistant.strategies.vwap_mean_reversion import VWAPMeanReversionStrategy

INST = InstrumentInfo(symbol="INFY", instrument_key="NSE_EQ|INE009A01021", sector="IT")


def _snap(
    tf: Timeframe,
    ts: datetime,
    close: float,
    *,
    rsi: float = 50.0,
    adx: float = 25.0,
    atr: float = 5.0,
    ema_mid: float = 1500.0,
    ema_slow: float = 1490.0,
    vwap: float = 1500.0,
    rel_vol: float = 1.0,
    breakout_up: bool = False,
    breakdown_down: bool = False,
    resistance: float | None = None,
    support: float | None = None,
    trend: str = "BULLISH",
) -> IndicatorSnapshot:
    return IndicatorSnapshot(
        instrument_key=INST.instrument_key,
        timeframe=tf,
        ts_ist=ts,
        bar_count=60,
        is_warmed_up=True,
        close=close,
        high=close + 2.0,
        low=close - 2.0,
        volume=10000,
        rsi=rsi,
        adx=adx,
        atr=atr,
        ema_fast=close,
        ema_mid=ema_mid,
        ema_slow=ema_slow,
        vwap=vwap,
        relative_volume=rel_vol,
        breakout_up=breakout_up,
        breakdown_down=breakdown_down,
        resistance_level=resistance,
        support_level=support,
        trend_direction=trend,
    )


def test_trend_pullback_bullish_and_bearish():
    ts = datetime(2026, 11, 27, 10, 30, tzinfo=IST)
    strat = TrendPullbackStrategy()
    mkt = MarketContext(regime=MarketRegime.TRENDING_BULLISH)

    # Bullish pullback near EMA20
    sctx_long = StockContext(
        instrument=INST,
        snap_5m=_snap(Timeframe.M5, ts, 1501.0, rsi=48.0, adx=26.0, ema_mid=1500.0, ema_slow=1485.0),
    )
    prop = strat.evaluate(sctx_long, mkt, [])
    assert prop is not None
    assert prop.direction == TradeDirection.LONG
    assert prop.gross_rr_ratio >= 2.0

    # Bearish pullback near EMA20
    sctx_short = StockContext(
        instrument=INST,
        snap_5m=_snap(Timeframe.M5, ts, 1499.0, rsi=52.0, adx=26.0, ema_mid=1500.0, ema_slow=1515.0, trend="BEARISH"),
    )
    prop_s = strat.evaluate(sctx_short, mkt, [])
    assert prop_s is not None
    assert prop_s.direction == TradeDirection.SHORT


def test_volume_breakout_and_opening_range_and_vwap_mean_reversion():
    ts = datetime(2026, 11, 27, 9, 35, tzinfo=IST)

    # 1. Volume Breakout (High Volatility / Trending)
    vb = VolumeBreakoutStrategy()
    sctx_vb = StockContext(
        instrument=INST,
        snap_5m=_snap(
            Timeframe.M5, ts, 1525.0, rel_vol=2.3, breakout_up=True, resistance=1520.0
        ),
    )
    prop_vb = vb.evaluate(sctx_vb, MarketContext(regime=MarketRegime.HIGH_VOLATILITY), [])
    assert prop_vb is not None
    assert prop_vb.direction == TradeDirection.LONG

    # 2. Opening Range Breakout (09:15-09:30 range: 1490..1510, breakout at 09:35)
    orb = OpeningRangeBreakoutStrategy()
    orb_bars = [
        CandleBar(
            instrument_key=INST.instrument_key,
            timeframe=Timeframe.M1,
            ts_ist=datetime(2026, 11, 27, 9, 15, tzinfo=IST) + timedelta(minutes=i),
            open=1500.0,
            high=1510.0,
            low=1490.0,
            close=1505.0,
            volume=1000,
            is_complete=True,
        )
        for i in range(5)
    ]
    sctx_orb = StockContext(
        instrument=INST,
        snap_1m=_snap(Timeframe.M1, ts, 1515.0, rel_vol=1.6),
    )
    prop_orb = orb.evaluate(sctx_orb, MarketContext(regime=MarketRegime.TRENDING_BULLISH), orb_bars)
    assert prop_orb is not None
    assert prop_orb.direction == TradeDirection.LONG

    # 3. VWAP Mean Reversion (Sideways/Ranging regime)
    mr = VWAPMeanReversionStrategy()
    sctx_mr = StockContext(
        instrument=INST,
        snap_5m=_snap(Timeframe.M5, ts, 1485.0, vwap=1500.0, atr=6.0, rsi=26.0, adx=16.0, trend="NEUTRAL"),
    )
    prop_mr = mr.evaluate(sctx_mr, MarketContext(regime=MarketRegime.RANGING), [])
    assert prop_mr is not None
    assert prop_mr.direction == TradeDirection.LONG
    assert prop_mr.target == 1500.0


def test_ranker_blocks_stale_and_returns_empty_when_unsuitable():
    ts = datetime(2026, 11, 27, 10, 0, tzinfo=IST)
    strat = TrendPullbackStrategy()
    mkt = MarketContext(regime=MarketRegime.TRENDING_BULLISH)
    sctx = StockContext(
        instrument=INST,
        snap_5m=_snap(Timeframe.M5, ts, 1501.0, rsi=48.0, adx=26.0, ema_mid=1500.0, ema_slow=1485.0),
        mtf_alignment="BULLISH_ALIGNED",
    )
    prop = strat.evaluate(sctx, mkt, [])
    assert prop is not None

    ranker = OpportunityRanker()
    assert ranker.score_and_rank([(prop, sctx)], mkt, DataFreshness.STALE) == []
    ranked = ranker.score_and_rank([(prop, sctx)], mkt, DataFreshness.REPLAY)
    assert len(ranked) == 1
    assert ranked[0].ranking_score > 0
