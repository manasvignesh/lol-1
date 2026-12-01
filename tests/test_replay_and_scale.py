"""Integration & scale test: 50 NSE stocks simultaneous replay, memory & latency."""

from pathlib import Path

import pytest

from nse_assistant.config import Settings
from nse_assistant.engine import MarketMonitorEngine
from nse_assistant.models import FeedStatus, Timeframe


@pytest.mark.asyncio
async def test_50_instruments_offline_replay_and_metrics(tmp_path: Path):
    settings = Settings(db_path=tmp_path / "replay50.db", mode="replay")
    engine = MarketMonitorEngine(settings)
    engine.initialize(sync_universe=False)
    assert len(engine.instruments) == 50

    # 20 minutes * 4 ticks/min * 50 stocks = 4,000 ticks
    await engine.run_replay(minutes=20, speed=0.0)
    health = engine.snapshot_health()

    assert health.feed_status == FeedStatus.REPLAY
    assert health.monitored_count == 50
    assert health.active_instruments == 50
    assert health.ticks_received == 4000
    assert health.duplicates_dropped == 0
    assert health.out_of_order_dropped == 0
    # 19 completed 1m bars + 3 completed 5m bars + 1 completed 15m bar = 23 bars * 50 = 1,150
    assert health.candles_emitted == 1150
    assert health.avg_tick_latency_ms < 5.0

    # Verify first & last instrument both have persisted 1m, 5m, 15m bars
    for inst in (engine.instruments[0], engine.instruments[-1]):
        assert len(engine.store.fetch_candles(inst.instrument_key, Timeframe.M1)) == 19
        assert len(engine.store.fetch_candles(inst.instrument_key, Timeframe.M5)) == 3
        assert len(engine.store.fetch_candles(inst.instrument_key, Timeframe.M15)) == 1

    engine.shutdown()
