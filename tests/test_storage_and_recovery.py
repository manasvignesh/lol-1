"""Tests for SQLite WAL persistence, restart survival, stale detection, and gap recovery."""

from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

from nse_assistant.config import Settings
from nse_assistant.engine import MarketMonitorEngine
from nse_assistant.market.calendar import NSECalendar
from nse_assistant.market.history import UpstoxHistoryClient
from nse_assistant.market.watchdog import FeedWatchdog
from nse_assistant.models import IST, FeedStatus, TickEvent, Timeframe


def test_sqlite_wal_survives_restart(tmp_path: Path):
    db_file = tmp_path / "state.db"
    settings = Settings(db_path=db_file, mode="replay")

    engine1 = MarketMonitorEngine(settings)
    engine1.initialize(sync_universe=False)
    assert engine1.store.journal_mode() == "wal"

    key = engine1.instruments[0].instrument_key
    engine1.ingest_tick(
        TickEvent(
            instrument_key=key,
            ltp=1500.0,
            volume_delta=100,
            timestamp_ist=datetime(2026, 11, 27, 9, 15, 10, tzinfo=IST),
        )
    )
    engine1.ingest_tick(
        TickEvent(
            instrument_key=key,
            ltp=1505.0,
            volume_delta=50,
            timestamp_ist=datetime(2026, 11, 27, 9, 16, 10, tzinfo=IST),
        )
    )
    engine1.shutdown()

    # New engine instance after restart
    engine2 = MarketMonitorEngine(settings)
    loaded_insts = engine2.store.load_instruments()
    assert len(loaded_insts) == 50
    bars = engine2.store.fetch_candles(key, Timeframe.M1, limit=10)
    assert len(bars) == 2
    assert bars[0].is_complete is True
    assert bars[0].close == 1500.0
    assert engine2.store.get_state("last_shutdown_ist") is not None
    engine2.shutdown()


def test_stale_data_detection_blocks_live_validity():
    cal = NSECalendar()
    key = "NSE_EQ|INE002A01018"
    wd = FeedWatchdog(cal, stale_threshold_sec=10.0, instrument_keys=[key])

    t0 = datetime(2026, 11, 27, 10, 0, 0, tzinfo=IST)
    wd.record_tick(key, t0)

    status_ok, active, stale = wd.evaluate_feed(now=datetime(2026, 11, 27, 10, 0, 8, tzinfo=IST))
    assert status_ok == FeedStatus.CONNECTED
    assert active == 1
    assert stale == 0

    # 12 seconds later (>10s threshold) -> MUST be marked STALE
    status_stale, active_s, stale_s = wd.evaluate_feed(
        now=datetime(2026, 11, 27, 10, 0, 12, tzinfo=IST)
    )
    assert status_stale == FeedStatus.STALE
    assert active_s == 0
    assert stale_s == 1


def test_gap_recovery_from_mocked_upstox_history(tmp_path: Path):
    settings = Settings(db_path=tmp_path / "gap.db", mode="live")
    engine = MarketMonitorEngine(settings)
    engine.initialize(sync_universe=False)
    key = engine.instruments[0].instrument_key

    # Mock HistoryV3Api response returning the missing 09:16 bar
    mock_api_client = MagicMock()
    hist_client = UpstoxHistoryClient(mock_api_client)
    mock_resp = MagicMock()
    mock_resp.data.candles = [
        ["2026-11-27T09:16:00+05:30", 101.0, 104.0, 100.5, 103.5, 5000, 0],
    ]
    hist_client._api.get_intra_day_candle_data = MagicMock(return_value=mock_resp)
    engine._history_client = hist_client

    # Tick at 09:15 then network drop -> next tick at 09:17
    engine.ingest_tick(
        TickEvent(
            instrument_key=key,
            ltp=100.0,
            volume_delta=10,
            timestamp_ist=datetime(2026, 11, 27, 9, 15, 5, tzinfo=IST),
        )
    )
    engine.ingest_tick(
        TickEvent(
            instrument_key=key,
            ltp=104.0,
            volume_delta=15,
            timestamp_ist=datetime(2026, 11, 27, 9, 17, 5, tzinfo=IST),
        )
    )

    bars = engine.store.fetch_candles(key, Timeframe.M1, limit=10)
    ts_list = [b.ts_ist for b in bars]
    assert datetime(2026, 11, 27, 9, 15, tzinfo=IST) in ts_list
    assert datetime(2026, 11, 27, 9, 16, tzinfo=IST) in ts_list
    assert engine.snapshot_health().gaps_recovered == 1
    engine.shutdown()
