"""Resumable 12-month Upstox historical candle acquisition & data integrity auditing."""

import time as _time
from datetime import date, datetime, time, timedelta

from pydantic import BaseModel, Field

from nse_assistant.market.calendar import NSECalendar
from nse_assistant.market.history import UpstoxHistoryClient
from nse_assistant.models import IST, CandleBar, InstrumentInfo, Timeframe
from nse_assistant.storage.sqlite_store import SQLiteStore


class DataIntegrityReport(BaseModel):
    """Audit report for historical OHLCV data quality and survivorship bias."""

    instrument_key: str
    timeframe: Timeframe
    total_bars: int
    duplicate_timestamps: int = 0
    out_of_order_bars: int = 0
    missing_intervals: int = 0
    abnormal_discontinuities: list[str] = Field(default_factory=list)
    survivorship_bias_note: str = (
        "Using current Nifty 50 constituents without historical index membership "
        "introduces survivorship bias; historical results must be interpreted accordingly."
    )


def audit_candle_integrity(
    bars: list[CandleBar],
    calendar: NSECalendar | None = None,
    jump_threshold_pct: float = 18.0,
) -> DataIntegrityReport:
    """Inspect a candle series for duplicates, OOO, missing bars, and corporate-action jumps."""
    if not bars:
        return DataIntegrityReport(
            instrument_key="UNKNOWN",
            timeframe=Timeframe.M1,
            total_bars=0,
        )

    cal = calendar or NSECalendar()
    inst_key = bars[0].instrument_key
    tf = bars[0].timeframe
    step = timedelta(minutes=tf.minutes)

    seen_ts: set[datetime] = set()
    dups = 0
    ooo = 0
    prev_ts: datetime | None = None

    for b in bars:
        if b.ts_ist in seen_ts:
            dups += 1
        seen_ts.add(b.ts_ist)
        if prev_ts is not None and b.ts_ist < prev_ts:
            ooo += 1
        prev_ts = b.ts_ist

    ordered = sorted(bars, key=lambda b: b.ts_ist)
    missing = 0
    discontinuities: list[str] = []

    for i in range(1, len(ordered)):
        prev_b = ordered[i - 1]
        curr_b = ordered[i]

        # Missing bar check within the same trading session
        if (
            prev_b.ts_ist.date() == curr_b.ts_ist.date()
            and cal.is_trading_day(curr_b.ts_ist.date())
            and time(9, 15) <= prev_b.ts_ist.time() < time(15, 30)
            and time(9, 15) <= curr_b.ts_ist.time() < time(15, 30)
        ):
            gap_mins = int((curr_b.ts_ist - prev_b.ts_ist).total_seconds() // 60)
            if gap_mins > tf.minutes:
                missing += (gap_mins // tf.minutes) - 1

        # Abnormal discontinuity / potential unadjusted split/bonus check
        if prev_b.close > 0:
            pct_jump = abs(curr_b.open - prev_b.close) / prev_b.close * 100.0
            if pct_jump >= jump_threshold_pct:
                discontinuities.append(
                    f"{curr_b.ts_ist.isoformat()}: {pct_jump:.1f}% jump "
                    f"({prev_b.close:.2f} -> {curr_b.open:.2f})"
                )

    return DataIntegrityReport(
        instrument_key=inst_key,
        timeframe=tf,
        total_bars=len(bars),
        duplicate_timestamps=dups,
        out_of_order_bars=ooo,
        missing_intervals=missing,
        abnormal_discontinuities=discontinuities,
    )


class HistoricalDatasetManager:
    """Resumable 12-month historical candle downloader backed by SQLite WAL."""

    def __init__(
        self,
        store: SQLiteStore,
        history_client: UpstoxHistoryClient | None = None,
        request_pause_sec: float = 0.15,
    ) -> None:
        self.store = store
        self.history_client = history_client
        self.request_pause_sec = request_pause_sec

    def download_12_months(
        self,
        instruments: list[InstrumentInfo],
        timeframes: tuple[Timeframe, ...] = (Timeframe.M1, Timeframe.M5, Timeframe.M15),
        end_date: date | None = None,
        months: int = 12,
    ) -> dict[str, int]:
        """Download and cache historical candles resumingly; raises if client is None."""
        if self.history_client is None:
            raise RuntimeError(
                "UpstoxHistoryClient unavailable (live Upstox credentials required)."
            )

        to_day = end_date or datetime.now(IST).date()
        start_day = to_day - timedelta(days=30 * months)
        saved_counts: dict[str, int] = {}

        for inst in instruments:
            for tf in timeframes:
                state_key = f"hist_sync:{inst.instrument_key}:{tf.value}"
                last_done_str = self.store.get_state(state_key)
                cursor = (
                    date.fromisoformat(last_done_str) + timedelta(days=1)
                    if last_done_str
                    else start_day
                )
                if cursor > to_day:
                    saved_counts[f"{inst.symbol}:{tf.value}"] = 0
                    continue

                total_for_pair = 0
                while cursor <= to_day:
                    chunk_end = min(cursor + timedelta(days=27), to_day)
                    bars = self.history_client.fetch_historical_candles(
                        inst.instrument_key, tf, cursor, chunk_end
                    )
                    total_for_pair += self.store.upsert_candles(bars)
                    self.store.set_state(state_key, chunk_end.isoformat(), datetime.now(IST))
                    cursor = chunk_end + timedelta(days=1)
                    if self.request_pause_sec > 0:
                        _time.sleep(self.request_pause_sec)

                saved_counts[f"{inst.symbol}:{tf.value}"] = total_for_pair

        return saved_counts
