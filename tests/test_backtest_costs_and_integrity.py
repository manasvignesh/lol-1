"""Tests for Indian NSE intraday transaction costs and historical data integrity."""

from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from nse_assistant.backtest.costs import NSECostModel
from nse_assistant.backtest.historical_data import (
    HistoricalDatasetManager,
    audit_candle_integrity,
)
from nse_assistant.models import IST, CandleBar, InstrumentInfo, Timeframe
from nse_assistant.storage.sqlite_store import SQLiteStore


def test_indian_cost_model_matches_manual_calculation():
    model = NSECostModel()
    # Buy 100 shares @ 1000 = 100,000; Sell 100 shares @ 1010 = 101,000
    # Gross PnL = +1000.00
    # Buy brokerage = min(20, 100) = 20.00; Sell brokerage = 20.00
    # STT = round(101000 * 0.00025, 2) = 25.25
    # NSE txn = 201000 * 0.0000322 = 6.4722
    # SEBI = 201000 * 0.000001 = 0.201
    # IPFT = 201000 * 0.000001 = 0.201
    # Stamp = round(100000 * 0.00003, 2) = 3.00
    # GST = (40 + 6.4722 + 0.201 + 0.201) * 0.18 = 8.437356
    # Total = 20+20+25.25+6.4722+0.201+0.201+3.00+8.437356 = 83.56
    bd = model.calculate_round_trip(
        trade_date=date(2026, 11, 27),
        qty=100,
        entry_price=1000.0,
        exit_price=1010.0,
    )
    assert bd.gross_pnl == 1000.0
    assert bd.buy_brokerage == 20.0
    assert bd.sell_brokerage == 20.0
    assert bd.stt == 25.25
    assert bd.stamp_duty == 3.0
    assert bd.total_statutory_and_brokerage == pytest.approx(83.56, abs=0.02)
    assert bd.net_pnl == pytest.approx(1000.0 - 83.56, abs=0.02)


def test_historical_data_integrity_and_resumable_download(tmp_path: Path):
    t0 = datetime(2026, 11, 27, 9, 15, tzinfo=IST)
    bars = [
        CandleBar(
            instrument_key="NSE_EQ|TEST",
            timeframe=Timeframe.M5,
            ts_ist=t0,
            open=100.0,
            high=101.0,
            low=99.0,
            close=100.0,
            volume=1000,
        ),
        # Duplicate timestamp
        CandleBar(
            instrument_key="NSE_EQ|TEST",
            timeframe=Timeframe.M5,
            ts_ist=t0,
            open=100.0,
            high=101.0,
            low=99.0,
            close=100.0,
            volume=1000,
        ),
        # Missing 09:20 bar + 25% abnormal discontinuity (e.g. unadjusted split)
        CandleBar(
            instrument_key="NSE_EQ|TEST",
            timeframe=Timeframe.M5,
            ts_ist=t0 + timedelta(minutes=10),
            open=75.0,
            high=76.0,
            low=74.0,
            close=75.0,
            volume=1000,
        ),
    ]
    report = audit_candle_integrity(bars)
    assert report.duplicate_timestamps == 1
    assert report.missing_intervals == 1
    assert len(report.abnormal_discontinuities) == 1
    assert "survivorship bias" in report.survivorship_bias_note.lower()

    # Resumable download state persistence
    store = SQLiteStore(tmp_path / "hist.db")
    mock_hist = MagicMock()
    mock_hist.fetch_historical_candles.return_value = [bars[0]]
    mgr = HistoricalDatasetManager(store, mock_hist, request_pause_sec=0.0)
    inst = InstrumentInfo(symbol="TEST", instrument_key="NSE_EQ|TEST")
    mgr.download_12_months([inst], timeframes=(Timeframe.M5,), end_date=date(2026, 11, 27), months=1)
    assert store.get_state("hist_sync:NSE_EQ|TEST:5m") == "2026-11-27"
    # Second call resumes and skips already-downloaded range
    mock_hist.fetch_historical_candles.reset_mock()
    mgr.download_12_months([inst], timeframes=(Timeframe.M5,), end_date=date(2026, 11, 27), months=1)
    mock_hist.fetch_historical_candles.assert_not_called()
    store.close()
