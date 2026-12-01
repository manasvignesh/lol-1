"""Stale market data detection, reconnect coordination, and gap-recovery watchdog."""

from datetime import datetime

from nse_assistant.market.calendar import NSECalendar
from nse_assistant.models import IST, FeedStatus


class FeedWatchdog:
    """Monitors per-instrument and global tick freshness to prevent acting on stale data."""

    def __init__(
        self,
        calendar: NSECalendar,
        stale_threshold_sec: float = 15.0,
        instrument_keys: list[str] | None = None,
    ) -> None:
        self.calendar = calendar
        self.stale_threshold_sec = stale_threshold_sec
        self.last_global_tick_ist: datetime | None = None
        self.last_tick_by_instrument: dict[str, datetime] = {}
        self._monitored = set(instrument_keys or [])

    def record_tick(self, instrument_key: str, ts_ist: datetime) -> None:
        """Update freshness timestamps on tick arrival."""
        ts = ts_ist.astimezone(IST) if ts_ist.tzinfo else ts_ist.replace(tzinfo=IST)
        if self.last_global_tick_ist is None or ts > self.last_global_tick_ist:
            self.last_global_tick_ist = ts
        prev = self.last_tick_by_instrument.get(instrument_key)
        if prev is None or ts > prev:
            self.last_tick_by_instrument[instrument_key] = ts
        self._monitored.add(instrument_key)

    def is_instrument_stale(self, instrument_key: str, now: datetime | None = None) -> bool:
        """Return True if an instrument has not ticked within threshold during open market."""
        current = now.astimezone(IST) if now else datetime.now(IST)
        if not self.calendar.is_market_open(current):
            return False
        last = self.last_tick_by_instrument.get(instrument_key)
        if last is None:
            return True
        return (current - last).total_seconds() > self.stale_threshold_sec

    def evaluate_feed(self, now: datetime | None = None) -> tuple[FeedStatus, int, int]:
        """Evaluate overall feed health.

        Returns (status, active_instruments, stale_instruments).
        Stale market data is explicitly flagged as FeedStatus.STALE so downstream
        consumers cannot treat it as valid live data.
        """
        current = now.astimezone(IST) if now else datetime.now(IST)
        if not self._monitored:
            return FeedStatus.DISCONNECTED, 0, 0

        if not self.calendar.is_market_open(current):
            active = len(self.last_tick_by_instrument)
            return FeedStatus.CONNECTED if active > 0 else FeedStatus.DISCONNECTED, active, 0

        stale_count = sum(
            1 for key in self._monitored if self.is_instrument_stale(key, current)
        )
        active_count = len(self._monitored) - stale_count

        if self.last_global_tick_ist is None:
            return FeedStatus.STALE, 0, len(self._monitored)

        global_age = (current - self.last_global_tick_ist).total_seconds()
        if global_age > self.stale_threshold_sec:
            return FeedStatus.STALE, active_count, stale_count

        return FeedStatus.CONNECTED, active_count, stale_count
