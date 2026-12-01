"""IST-aligned 1m, 5m, and 15m OHLCV candle aggregator with dedup, OOO, and gap detection."""

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from nse_assistant.models import IST, CandleBar, TickEvent, Timeframe


def align_bar_timestamp(ts_ist: datetime, timeframe: Timeframe) -> datetime:
    """Align an IST timestamp to its NSE bar start (anchored at 00:00 / 09:15 IST)."""
    ts = ts_ist.astimezone(IST) if ts_ist.tzinfo else ts_ist.replace(tzinfo=IST)
    tf_min = timeframe.minutes
    floored_minute = (ts.minute // tf_min) * tf_min
    return ts.replace(minute=floored_minute, second=0, microsecond=0)


@dataclass
class _WorkingBar:
    instrument_key: str
    timeframe: Timeframe
    ts_ist: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int = 0
    tick_count: int = 0

    def to_candle(self, is_complete: bool) -> CandleBar:
        return CandleBar(
            instrument_key=self.instrument_key,
            timeframe=self.timeframe,
            ts_ist=self.ts_ist,
            open=self.open,
            high=self.high,
            low=self.low,
            close=self.close,
            volume=self.volume,
            tick_count=self.tick_count,
            is_complete=is_complete,
        )


@dataclass
class DetectedGap:
    """Represents a missing candle interval detected during bar rollover."""

    instrument_key: str
    timeframe: Timeframe
    missing_from_ist: datetime
    missing_to_ist: datetime


@dataclass
class AggregationResult:
    """Result of processing a single tick across all timeframes."""

    completed_bars: list[CandleBar] = field(default_factory=list)
    detected_gaps: list[DetectedGap] = field(default_factory=list)
    is_duplicate: bool = False
    is_out_of_order: bool = False


class CandleAggregator:
    """Aggregates ticks into 1m, 5m, and 15m bars with duplicate/OOO/gap handling."""

    TIMEFRAMES = (Timeframe.M1, Timeframe.M5, Timeframe.M15)

    def __init__(self, dedup_window: int = 512) -> None:
        self._open_bars: dict[tuple[str, Timeframe], _WorkingBar] = {}
        self._last_cum_vol: dict[str, int] = {}
        self._seen_keys: dict[str, deque[tuple]] = {}
        self._seen_sets: dict[str, set[tuple]] = {}
        self._dedup_window = dedup_window

    def _is_duplicate(self, tick: TickEvent) -> bool:
        key = (
            tick.timestamp_ist.isoformat(),
            tick.ltp,
            tick.volume_delta,
            tick.cumulative_volume,
            tick.sequence_id,
        )
        seen_set = self._seen_sets.setdefault(tick.instrument_key, set())
        if key in seen_set:
            return True
        q = self._seen_keys.setdefault(tick.instrument_key, deque())
        if len(q) >= self._dedup_window:
            oldest = q.popleft()
            seen_set.discard(oldest)
        q.append(key)
        seen_set.add(key)
        return False

    def _resolve_volume_delta(self, tick: TickEvent) -> int:
        if tick.cumulative_volume is not None:
            prev = self._last_cum_vol.get(tick.instrument_key)
            self._last_cum_vol[tick.instrument_key] = tick.cumulative_volume
            if prev is None or tick.cumulative_volume < prev:
                return tick.volume_delta
            return max(0, tick.cumulative_volume - prev)
        return tick.volume_delta

    def process_tick(self, tick: TickEvent) -> AggregationResult:
        """Ingest one normalized tick and emit any newly completed 1m/5m/15m bars."""
        result = AggregationResult()
        if self._is_duplicate(tick):
            result.is_duplicate = True
            return result

        vol_delta = self._resolve_volume_delta(tick)

        for tf in self.TIMEFRAMES:
            bar_ts = align_bar_timestamp(tick.timestamp_ist, tf)
            slot = (tick.instrument_key, tf)
            current = self._open_bars.get(slot)

            if current is None:
                self._open_bars[slot] = _WorkingBar(
                    instrument_key=tick.instrument_key,
                    timeframe=tf,
                    ts_ist=bar_ts,
                    open=tick.ltp,
                    high=tick.ltp,
                    low=tick.ltp,
                    close=tick.ltp,
                    volume=vol_delta,
                    tick_count=1,
                )
                continue

            if bar_ts < current.ts_ist:
                result.is_out_of_order = True
                continue

            if bar_ts == current.ts_ist:
                current.high = max(current.high, tick.ltp)
                current.low = min(current.low, tick.ltp)
                current.close = tick.ltp
                current.volume += vol_delta
                current.tick_count += 1
                continue

            # Boundary rolled over -> finalize previous bar
            result.completed_bars.append(current.to_candle(is_complete=True))

            step = timedelta(minutes=tf.minutes)
            expected_next = current.ts_ist + step
            if bar_ts > expected_next and current.ts_ist.date() == bar_ts.date():
                result.detected_gaps.append(
                    DetectedGap(
                        instrument_key=tick.instrument_key,
                        timeframe=tf,
                        missing_from_ist=expected_next,
                        missing_to_ist=bar_ts - step,
                    )
                )

            self._open_bars[slot] = _WorkingBar(
                instrument_key=tick.instrument_key,
                timeframe=tf,
                ts_ist=bar_ts,
                open=tick.ltp,
                high=tick.ltp,
                low=tick.ltp,
                close=tick.ltp,
                volume=vol_delta,
                tick_count=1,
            )

        return result

    def get_incomplete_bar(self, instrument_key: str, timeframe: Timeframe) -> CandleBar | None:
        """Inspect the current in-progress (incomplete) bar without finalizing it."""
        bar = self._open_bars.get((instrument_key, timeframe))
        return bar.to_candle(is_complete=False) if bar else None

    def flush_incomplete(self) -> list[CandleBar]:
        """Return all in-progress bars marked as incomplete (e.g. on shutdown)."""
        return [bar.to_candle(is_complete=False) for bar in self._open_bars.values()]
