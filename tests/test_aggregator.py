"""Tests for 1m/5m/15m OHLCV aggregation, duplicates, OOO, incomplete bars, and gaps."""

from datetime import datetime

from nse_assistant.market.aggregator import CandleAggregator
from nse_assistant.models import IST, TickEvent, Timeframe


def _tick(hh: int, mm: int, ss: int, ltp: float, vol: int = 10, seq: str = "") -> TickEvent:
    return TickEvent(
        instrument_key="NSE_EQ|INE002A01018",
        ltp=ltp,
        volume_delta=vol,
        timestamp_ist=datetime(2026, 11, 27, hh, mm, ss, tzinfo=IST),
        sequence_id=seq,
    )


def test_reference_1m_5m_15m_ohlcv_and_incomplete_bar():
    agg = CandleAggregator()

    # Minute 09:15 (3 ticks) -> Open=100, High=105, Low=98, Close=102, Vol=60
    assert agg.process_tick(_tick(9, 15, 5, 100.0, 20, "1")).completed_bars == []
    assert agg.process_tick(_tick(9, 15, 25, 105.0, 15, "2")).completed_bars == []
    assert agg.process_tick(_tick(9, 15, 50, 98.0, 10, "3")).completed_bars == []
    assert agg.process_tick(_tick(9, 15, 59, 102.0, 15, "4")).completed_bars == []

    inc_1m = agg.get_incomplete_bar("NSE_EQ|INE002A01018", Timeframe.M1)
    assert inc_1m is not None
    assert inc_1m.is_complete is False
    assert (inc_1m.open, inc_1m.high, inc_1m.low, inc_1m.close, inc_1m.volume) == (
        100.0,
        105.0,
        98.0,
        102.0,
        60,
    )

    # Rollover into 09:16 finalizes 09:15 1m bar
    res_16 = agg.process_tick(_tick(9, 16, 1, 103.0, 25, "5"))
    assert len(res_16.completed_bars) == 1
    b1 = res_16.completed_bars[0]
    assert b1.timeframe == Timeframe.M1
    assert b1.ts_ist == datetime(2026, 11, 27, 9, 15, tzinfo=IST)
    assert b1.is_complete is True
    assert (b1.open, b1.high, b1.low, b1.close, b1.volume) == (100.0, 105.0, 98.0, 102.0, 60)

    # Rollover into 09:20 finalizes 09:16 1m bar AND 09:15 5m bar
    res_20 = agg.process_tick(_tick(9, 20, 2, 110.0, 30, "6"))
    tfs = {b.timeframe: b for b in res_20.completed_bars}
    assert Timeframe.M1 in tfs
    assert Timeframe.M5 in tfs
    b5 = tfs[Timeframe.M5]
    assert b5.ts_ist == datetime(2026, 11, 27, 9, 15, tzinfo=IST)
    assert (b5.open, b5.high, b5.low, b5.close, b5.volume) == (100.0, 105.0, 98.0, 103.0, 85)

    # Rollover into 09:30 finalizes 09:15 15m bar
    res_30 = agg.process_tick(_tick(9, 30, 0, 112.0, 10, "7"))
    tfs30 = {b.timeframe: b for b in res_30.completed_bars}
    assert Timeframe.M15 in tfs30
    b15 = tfs30[Timeframe.M15]
    assert b15.ts_ist == datetime(2026, 11, 27, 9, 15, tzinfo=IST)
    assert (b15.open, b15.high, b15.low, b15.close, b15.volume) == (100.0, 110.0, 98.0, 110.0, 115)


def test_duplicate_out_of_order_and_gap_detection():
    agg = CandleAggregator()
    t1 = _tick(9, 15, 10, 200.0, 50, "seq-1")
    agg.process_tick(t1)

    # Exact duplicate tick must be dropped
    dup = agg.process_tick(t1)
    assert dup.is_duplicate is True
    assert dup.completed_bars == []

    # Advance to 09:18 -> detects 1m gap for 09:16..09:17
    res_18 = agg.process_tick(_tick(9, 18, 5, 205.0, 20, "seq-2"))
    assert len(res_18.detected_gaps) == 1
    gap = res_18.detected_gaps[0]
    assert gap.timeframe == Timeframe.M1
    assert gap.missing_from_ist == datetime(2026, 11, 27, 9, 16, tzinfo=IST)
    assert gap.missing_to_ist == datetime(2026, 11, 27, 9, 17, tzinfo=IST)

    # Out-of-order tick from 09:16 must be rejected without corrupting 09:18 bar
    ooo = agg.process_tick(_tick(9, 16, 30, 999.0, 999, "seq-old"))
    assert ooo.is_out_of_order is True
    inc = agg.get_incomplete_bar("NSE_EQ|INE002A01018", Timeframe.M1)
    assert inc is not None
    assert inc.high == 205.0
