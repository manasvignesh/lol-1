"""Mandatory P0 tests proving zero 5m/15m look-ahead bias and deterministic completion semantics."""

from datetime import datetime, timedelta

from nse_assistant.analysis.context import MarketContext, MarketRegime, StockContext
from nse_assistant.analysis.pipeline import AnalysisPipeline
from nse_assistant.backtest.simulator import BacktestConfig, EventDrivenBacktester
from nse_assistant.models import IST, CandleBar, InstrumentInfo, Timeframe
from nse_assistant.strategies.base import StrategyProposal, TradeDirection

INFY = InstrumentInfo(symbol="INFY", instrument_key="NSE_EQ|INE009A01021", sector="IT")
TCS = InstrumentInfo(symbol="TCS", instrument_key="NSE_EQ|INE467B01029", sector="IT")


def _candle(
    inst: InstrumentInfo,
    tf: Timeframe,
    ts: datetime,
    close: float,
    *,
    is_complete: bool = True,
) -> CandleBar:
    return CandleBar(
        instrument_key=inst.instrument_key,
        timeframe=tf,
        ts_ist=ts,
        open=close - 1.0,
        high=close + 1.0,
        low=close - 2.0,
        close=close,
        volume=1000,
        is_complete=is_complete,
    )


class _SpyContextStrategy:
    """Records exact timestamps at which 1m, 5m, and 15m bars become visible."""

    strategy_id = "spy_no_lookahead"
    enabled = True
    requires_completed_candle = True
    suitable_regimes = tuple(MarketRegime)

    def __init__(self) -> None:
        self.observations: list[tuple[datetime, datetime | None, datetime | None, datetime | None]] = []

    def evaluate(
        self, stock_ctx: StockContext, market_ctx: MarketContext, completed_bars_1m: list[CandleBar]
    ) -> StrategyProposal | None:
        if stock_ctx.instrument.instrument_key != INFY.instrument_key:
            return None
        if stock_ctx.snap_1m is None:
            return None
        # Decision timestamp when the latest 1m bar completed
        decision_ts = stock_ctx.snap_1m.ts_ist + timedelta(minutes=1)
        self.observations.append(
            (
                decision_ts,
                stock_ctx.snap_1m.ts_ist,
                stock_ctx.snap_5m.ts_ist if stock_ctx.snap_5m else None,
                stock_ctx.snap_15m.ts_ist if stock_ctx.snap_15m else None,
            )
        )
        return None


def test_5m_and_15m_candle_completion_visibility():
    """
    Prove:
    - 5m bar opening at 09:15 (completing at 09:20) is NEVER visible at T+1..T+4 (09:16..09:19).
    - 5m bar opening at 09:15 becomes visible at T+5 (09:20).
    - 15m bar opening at 09:15 (completing at 09:30) is NEVER visible before T+15 (09:16..09:29).
    - 15m bar opening at 09:15 becomes visible at T+15 (09:30).
    """
    t0 = datetime(2026, 11, 27, 9, 15, tzinfo=IST)
    bars: list[CandleBar] = []
    for i in range(16):  # 09:15 .. 09:30 (1m completions at 09:16 .. 09:31)
        bars.append(_candle(INFY, Timeframe.M1, t0 + timedelta(minutes=i), 1500.0 + i))
    for i in range(3):  # 09:15, 09:20, 09:25 5m bars -> complete at 09:20, 09:25, 09:30
        bars.append(_candle(INFY, Timeframe.M5, t0 + timedelta(minutes=5 * i), 1510.0 + i))
    # One 15m bar opening at 09:15 -> completes at 09:30
    bars.append(_candle(INFY, Timeframe.M15, t0, 1520.0))

    spy = _SpyContextStrategy()
    bt = EventDrivenBacktester(BacktestConfig())
    bt.run(bars, [INFY], strategies=[spy])

    by_decision = {obs[0]: obs for obs in spy.observations}

    # T+1 .. T+4 (09:16 .. 09:19): neither 5m nor 15m may exist
    for m in (1, 2, 3, 4):
        ts = t0 + timedelta(minutes=m)
        assert ts in by_decision
        _, _, s5_ts, s15_ts = by_decision[ts]
        assert s5_ts is None, f"5m look-ahead leaked at T+{m} ({ts})"
        assert s15_ts is None, f"15m look-ahead leaked before T+15 ({ts})"

    # T+5 (09:20): 5m bar opening at 09:15 becomes available; 15m still unavailable
    _, _, s5_at_5, s15_at_5 = by_decision[t0 + timedelta(minutes=5)]
    assert s5_at_5 == t0
    assert s15_at_5 is None

    # T+6 .. T+9 (09:21 .. 09:24): second 5m bar (09:20) must NOT leak before 09:25; 15m still None
    for m in (6, 7, 8, 9, 10, 11, 12, 13, 14):
        ts = t0 + timedelta(minutes=m)
        _, _, s5_ts, s15_ts = by_decision[ts]
        assert s15_ts is None, f"15m look-ahead leaked at T+{m} ({ts})"
        if m < 10:
            assert s5_ts == t0
        else:
            assert s5_ts == t0 + timedelta(minutes=5)

    # T+15 (09:30): 15m bar opening at 09:15 becomes available alongside 5m(09:25)
    _, _, s5_at_15, s15_at_15 = by_decision[t0 + timedelta(minutes=15)]
    assert s5_at_15 == t0 + timedelta(minutes=10)
    assert s15_at_15 == t0


def test_simultaneous_completion_ordering_is_deterministic(monkeypatch):
    """When 1m, 5m, and 15m candles complete at the same timestamp, ordering is M1 -> M5 -> M15."""
    t0 = datetime(2026, 11, 27, 9, 15, tzinfo=IST)
    # Shuffle input bars across stocks & timeframes, all completing at 09:30
    bars = [
        _candle(TCS, Timeframe.M15, t0, 3500.0),
        _candle(INFY, Timeframe.M5, t0 + timedelta(minutes=10), 1505.0),
        _candle(TCS, Timeframe.M1, t0 + timedelta(minutes=14), 3501.0),
        _candle(INFY, Timeframe.M15, t0, 1515.0),
        _candle(TCS, Timeframe.M5, t0 + timedelta(minutes=10), 3505.0),
        _candle(INFY, Timeframe.M1, t0 + timedelta(minutes=14), 1501.0),
    ]

    recorded_batches: list[list[tuple[Timeframe, str, datetime]]] = []
    orig = AnalysisPipeline.process_completed_bars

    def _spy_process(self, completed_bars, instruments, freshness, now_ist):
        recorded_batches.append([(b.timeframe, b.instrument_key, b.ts_ist) for b in completed_bars])
        return orig(self, completed_bars, instruments, freshness, now_ist)

    monkeypatch.setattr(AnalysisPipeline, "process_completed_bars", _spy_process)

    bt = EventDrivenBacktester(BacktestConfig())
    bt.run(bars, [TCS, INFY], strategies=[])

    assert len(recorded_batches) == 1
    batch = recorded_batches[0]
    expected_order = [
        (Timeframe.M1, INFY.instrument_key, t0 + timedelta(minutes=14)),
        (Timeframe.M1, TCS.instrument_key, t0 + timedelta(minutes=14)),
        (Timeframe.M5, INFY.instrument_key, t0 + timedelta(minutes=10)),
        (Timeframe.M5, TCS.instrument_key, t0 + timedelta(minutes=10)),
        (Timeframe.M15, INFY.instrument_key, t0),
        (Timeframe.M15, TCS.instrument_key, t0),
    ]
    assert batch == expected_order


def test_no_lookahead_across_session_boundary_and_missing_candles(monkeypatch):
    """
    Verify:
    - A 5m candle starting at 15:25 completes at 15:30 on Day 1, and never affects Day 1 15:26..15:29.
    - Day 2 09:15 1m execution never receives Day 2 09:15 5m/15m candles ahead of 09:20/09:30.
    - Missing intervals do NOT create artificial completed bars.
    - Incomplete (is_complete=False) bars are never consumed.
    """
    day1_close = datetime(2026, 11, 26, 15, 25, tzinfo=IST)
    day2_open = datetime(2026, 11, 27, 9, 15, tzinfo=IST)

    bars = [
        # Day 1 15:25..15:26 (1m) + 15:25 (5m)
        _candle(INFY, Timeframe.M1, day1_close, 1500.0),
        _candle(INFY, Timeframe.M1, day1_close + timedelta(minutes=1), 1501.0),
        _candle(INFY, Timeframe.M5, day1_close, 1505.0),
        # Day 2 09:15 1m (note 09:16 is MISSING!), 09:17 1m, incomplete 09:18 1m, plus 09:15 5m
        _candle(INFY, Timeframe.M1, day2_open, 1520.0),
        _candle(INFY, Timeframe.M1, day2_open + timedelta(minutes=2), 1522.0),
        _candle(INFY, Timeframe.M1, day2_open + timedelta(minutes=3), 9999.0, is_complete=False),
        _candle(INFY, Timeframe.M5, day2_open, 1530.0),
    ]

    actual_observations: list[tuple[datetime, datetime | None, datetime | None]] = []
    orig = AnalysisPipeline.process_completed_bars

    def _spy_process(self, completed_bars, instruments, freshness, now_ist):
        res = orig(self, completed_bars, instruments, freshness, now_ist)
        s1 = self.analyzer.get_snapshot(INFY.instrument_key, Timeframe.M1)
        s5 = self.analyzer.get_snapshot(INFY.instrument_key, Timeframe.M5)
        actual_observations.append((now_ist, s1.ts_ist if s1 else None, s5.ts_ist if s5 else None))
        return res

    monkeypatch.setattr(AnalysisPipeline, "process_completed_bars", _spy_process)

    bt = EventDrivenBacktester(BacktestConfig())
    bt.run(bars, [INFY], strategies=[])

    # Every observed 5m timestamp must satisfy snap_5m.completed_at_ist <= actual simulator now_ist
    for decision_ts, snap1_ts, snap5_ts in actual_observations:
        assert snap1_ts != day2_open + timedelta(minutes=3)  # incomplete bar ignored
        assert snap1_ts != day2_open + timedelta(minutes=1)  # missing bar never fabricated
        if snap5_ts is not None:
            assert snap5_ts + timedelta(minutes=5) <= decision_ts

    obs_by_ts = {obs[0]: obs for obs in actual_observations}
    # At Day 1 15:26 (day1_close+1m), Day 1 15:25 5m bar MUST NOT be visible
    assert obs_by_ts[day1_close + timedelta(minutes=1)][2] is None
    # At Day 1 15:30 (day1_close+5m), Day 1 15:25 5m bar completes and becomes visible
    assert obs_by_ts[day1_close + timedelta(minutes=5)][2] == day1_close
    # At Day 2 09:16 (day2_open+1m), Day 2 09:15 5m bar MUST NOT be visible (still sees Day 1 15:25)
    assert obs_by_ts[day2_open + timedelta(minutes=1)][2] == day1_close
    # Missing 09:16 bar means there is NO completion event at 09:17
    assert (day2_open + timedelta(minutes=2)) not in obs_by_ts
    # Incomplete 09:18 bar produces NO completion event at 09:19
    assert (day2_open + timedelta(minutes=4)) not in obs_by_ts
    # Day 2 09:15 5m becomes visible at 09:20
    assert obs_by_ts[day2_open + timedelta(minutes=5)][2] == day2_open
