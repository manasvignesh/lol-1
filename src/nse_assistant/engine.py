"""Core headless monitoring engine coordinating data, aggregation, watchdog, and storage."""

import asyncio
import os
import time
from datetime import datetime, timedelta

from nse_assistant.ai.antigravity_provider import AntigravityCLIProvider, AntigravityConfig
from nse_assistant.ai.coordinator import EventDrivenIntelligenceCoordinator
from nse_assistant.ai.queue import AsyncInferenceQueue
from nse_assistant.ai.schemas import CompactCandle, MarketIntelligenceInput
from nse_assistant.alerts.bot import TradingTelegramBot
from nse_assistant.alerts.dispatcher import NotificationPriority, PriorityNotificationDispatcher
from nse_assistant.alerts.formatter import format_entry_notification, format_exit_notification
from nse_assistant.analysis.pipeline import AnalysisPipeline
from nse_assistant.analysis.ranker import DataFreshness
from nse_assistant.auth.token_store import UpstoxAuthManager
from nse_assistant.backtest.validation import QualificationStatus
from nse_assistant.config import Settings
from nse_assistant.market.aggregator import CandleAggregator, DetectedGap
from nse_assistant.market.calendar import NSECalendar
from nse_assistant.market.history import UpstoxHistoryClient
from nse_assistant.market.replay import generate_synthetic_session_ticks, stream_replay_ticks
from nse_assistant.market.universe import load_or_sync_universe
from nse_assistant.market.watchdog import FeedWatchdog
from nse_assistant.market.ws_client import UpstoxWebSocketClient
from nse_assistant.models import (
    IST,
    CandleBar,
    FeedStatus,
    InstrumentInfo,
    SystemHealth,
    TickEvent,
    Timeframe,
)
from nse_assistant.risk.daily_config import DailyConfigManager, DailyTradingConfig
from nse_assistant.risk.engine import RiskAndExitEngine
from nse_assistant.storage.sqlite_store import SQLiteStore


def _get_process_memory_mb() -> float:
    """Return current process RSS in MB on Windows/POSIX without mandatory psutil."""
    try:
        import ctypes
        from ctypes import wintypes

        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
        ctypes.windll.kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        handle = ctypes.windll.kernel32.GetCurrentProcess()
        fn = getattr(ctypes.windll.kernel32, "K32GetProcessMemoryInfo", None) or ctypes.windll.psapi.GetProcessMemoryInfo
        fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wintypes.DWORD]
        fn.restype = wintypes.BOOL
        if fn(handle, ctypes.byref(counters), counters.cb):
            return counters.WorkingSetSize / (1024 * 1024)
    except Exception:
        pass
    return 0.0


class MarketMonitorEngine:
    """Headless orchestrator for 50-stock NSE monitoring, candle aggregation, and recovery."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.store = SQLiteStore(settings.db_path)
        self.calendar = NSECalendar()
        self.aggregator = CandleAggregator()
        self.analysis = AnalysisPipeline()
        self.instruments: list[InstrumentInfo] = []
        self.universe_source: str = "unknown"
        self.watchdog = FeedWatchdog(self.calendar, settings.stale_threshold_sec)
        self._history_client: UpstoxHistoryClient | None = None
        self._ws_client: UpstoxWebSocketClient | None = None
        self._stop_event = asyncio.Event()

        self._ticks_received = 0
        self._candles_emitted = 0
        self._duplicates_dropped = 0
        self._out_of_order_dropped = 0
        self._gaps_recovered = 0
        self._reconnect_count = 0
        self._feed_status = FeedStatus.DISCONNECTED
        self._tick_latencies_ms: list[float] = []
        self._rate_window_start = time.perf_counter()
        self._rate_window_ticks = 0
        self._ticks_per_sec = 0.0
        self._latest_prices: dict[str, float] = {}

        self.risk_engine: RiskAndExitEngine | None = None
        self.ai_provider: AntigravityCLIProvider | None = None
        self.ai_coordinator: EventDrivenIntelligenceCoordinator | None = None
        self.ai_queue: AsyncInferenceQueue | None = None
        self.notifier: PriorityNotificationDispatcher | None = None
        self.telegram_bot: TradingTelegramBot | None = None

    def initialize(self, sync_universe: bool = False) -> None:
        """Load universe, persist to SQLite, and initialize watchdog."""
        self.instruments, self.universe_source = load_or_sync_universe(
            self.settings.universe_cache_path, force_sync=sync_universe
        )
        self.store.upsert_instruments(self.instruments)
        keys = [i.instrument_key for i in self.instruments]
        self.watchdog = FeedWatchdog(
            self.calendar, self.settings.stale_threshold_sec, instrument_keys=keys
        )
        today = datetime.now(IST).date()
        daily_cfg = DailyConfigManager(self.store).load(today) or DailyTradingConfig(
            session_date=today, mode="research_paper"
        )
        self.risk_engine = RiskAndExitEngine(self.store, daily_cfg)
        self.ai_provider = AntigravityCLIProvider(
            AntigravityConfig(model="gemini-4-hydrogen-low", use_persistent_session=True)
        )
        self.ai_coordinator = EventDrivenIntelligenceCoordinator(self.ai_provider)
        self.ai_queue = AsyncInferenceQueue(self.ai_coordinator)
        self.store.set_state("last_startup_ist", datetime.now(IST).isoformat(), datetime.now(IST))

    def warmup_history(self, history_client: UpstoxHistoryClient | None = None) -> int:
        """Fetch historical 1m/5m/15m candles for indicator warm-up and store in SQLite."""
        client = history_client or self._history_client
        if client is None:
            return 0
        today = datetime.now(IST).date()
        from_day = today - timedelta(days=self.settings.warmup_days)
        total_saved = 0
        for inst in self.instruments:
            for tf in (Timeframe.M1, Timeframe.M5, Timeframe.M15):
                bars = client.fetch_historical_candles(inst.instrument_key, tf, from_day, today)
                total_saved += self.store.upsert_candles(bars)
                self.analysis.preload_history(bars)
        return total_saved

    def recover_gap(
        self, gap: DetectedGap, history_client: UpstoxHistoryClient | None = None
    ) -> int:
        """Recover missing intraday candles via Upstox HistoryV3Api."""
        client = history_client or self._history_client
        if client is None:
            return 0
        bars = client.fetch_intraday_candles(gap.instrument_key, gap.timeframe)
        missing = [
            b for b in bars if gap.missing_from_ist <= b.ts_ist <= gap.missing_to_ist
        ]
        if missing:
            saved = self.store.upsert_candles(missing)
            self._gaps_recovered += saved
            self.store.log_health_event(
                datetime.now(IST),
                "GAP_RECOVERED",
                f"{gap.instrument_key} {gap.timeframe.value} ({saved} bars)",
            )
            return saved
        return 0

    def ingest_tick(self, tick: TickEvent) -> list[CandleBar]:
        """Process a single tick, update watchdog/metrics, and persist completed bars."""
        t0 = time.perf_counter()
        self._ticks_received += 1
        self._rate_window_ticks += 1
        self._latest_prices[tick.instrument_key] = tick.ltp
        self.watchdog.record_tick(tick.instrument_key, tick.timestamp_ist)

        if self.risk_engine is not None:
            exits = self.risk_engine.monitor_positions(self._latest_prices, tick.timestamp_ist)
            if self.notifier is not None and exits:
                chat_ids = self.settings.parsed_allowed_chat_ids()
                for ex in exits:
                    pos = self.risk_engine.positions._positions.get(ex.position_id)
                    if pos is not None:
                        txt, kb = format_exit_notification(pos, ex, self.risk_engine.cost_model)
                        for cid in chat_ids:
                            self.notifier.enqueue(
                                event_id=f"exit:{ex.position_id}:{ex.trigger_reason}",
                                chat_id=cid,
                                priority=NotificationPriority.CRITICAL_EXIT,
                                text=txt,
                                reply_markup=kb,
                                detected_at_ist=ex.ts_ist,
                            )

        res = self.aggregator.process_tick(tick)
        if res.is_duplicate:
            self._duplicates_dropped += 1
        if res.is_out_of_order:
            self._out_of_order_dropped += 1
        if res.completed_bars:
            self.store.upsert_candles(res.completed_bars)
            self._candles_emitted += len(res.completed_bars)
            if self.settings.mode == "replay":
                freshness = DataFreshness.REPLAY
            else:
                wd_status, _, _ = self.watchdog.evaluate_feed(tick.timestamp_ist)
                freshness = DataFreshness.STALE if wd_status == FeedStatus.STALE else DataFreshness.LIVE
            newly_qualified = self.analysis.process_completed_bars(
                res.completed_bars,
                self.instruments,
                freshness=freshness,
                now_ist=tick.timestamp_ist,
            )
            if self.risk_engine is not None and newly_qualified:
                for sig in newly_qualified:
                    dec, pos = self.risk_engine.evaluate_and_reserve(
                        sig.candidate, tick.timestamp_ist
                    )
                    if dec.eligible and pos is not None and dec.sizing is not None and self.notifier is not None:
                        txt, kb = format_entry_notification(sig.candidate, pos, dec.sizing)
                        for cid in self.settings.parsed_allowed_chat_ids():
                            self.notifier.enqueue(
                                event_id=f"entry:{pos.position_id}",
                                chat_id=cid,
                                priority=NotificationPriority.ENTRY,
                                text=txt,
                                reply_markup=kb,
                                detected_at_ist=sig.candidate.detected_at_ist,
                            )
        for gap in res.detected_gaps:
            self.recover_gap(gap)

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self._tick_latencies_ms.append(elapsed_ms)
        if len(self._tick_latencies_ms) > 1000:
            self._tick_latencies_ms = self._tick_latencies_ms[-500:]

        now_perf = time.perf_counter()
        dt = now_perf - self._rate_window_start
        if dt >= 1.0:
            self._ticks_per_sec = self._rate_window_ticks / dt
            self._rate_window_start = now_perf
            self._rate_window_ticks = 0

        return res.completed_bars

    def snapshot_health(self, now: datetime | None = None) -> SystemHealth:
        """Build current system health snapshot (explicitly flags STALE feeds)."""
        current = now.astimezone(IST) if now else datetime.now(IST)
        if self.settings.mode == "replay":
            status = FeedStatus.REPLAY
            active = len(self.watchdog.last_tick_by_instrument)
            stale = 0
        else:
            status, active, stale = self.watchdog.evaluate_feed(current)
            if self._feed_status in (FeedStatus.CONNECTING, FeedStatus.RECOVERING):
                status = self._feed_status

        avg_lat = (
            sum(self._tick_latencies_ms) / len(self._tick_latencies_ms)
            if self._tick_latencies_ms
            else 0.0
        )
        return SystemHealth(
            mode=self.settings.mode,
            feed_status=status,
            session_state=self.calendar.session_state(current),
            monitored_count=len(self.instruments),
            active_instruments=active,
            stale_instruments=stale,
            ticks_received=self._ticks_received,
            ticks_per_sec=self._ticks_per_sec,
            candles_emitted=self._candles_emitted,
            duplicates_dropped=self._duplicates_dropped,
            out_of_order_dropped=self._out_of_order_dropped,
            gaps_recovered=self._gaps_recovered,
            reconnect_count=self._reconnect_count,
            last_tick_ist=self.watchdog.last_global_tick_ist,
            memory_mb=_get_process_memory_mb(),
            avg_tick_latency_ms=avg_lat,
            active_signals=len(self.analysis.lifecycle.active_signals()),
            qualified_signals=len(self.analysis.lifecycle.qualified_signals()),
            analysis_latency_ms=self.analysis.last_analysis_ms,
        )

    async def run_replay(self, minutes: int = 5, speed: float = 20.0) -> None:
        """Run offline synthetic/historical replay across all 50 instruments."""
        ticks = generate_synthetic_session_ticks(self.instruments, minutes=minutes)
        async for tick in stream_replay_ticks(ticks, speed=speed, stop_event=self._stop_event):
            self.ingest_tick(tick)

    async def run_live(self) -> None:
        """Connect to Upstox MarketDataStreamerV3 and monitor all 50 NSE stocks."""
        auth = UpstoxAuthManager(self.settings)
        api_client = auth.create_api_client()
        self._history_client = UpstoxHistoryClient(api_client)
        self.warmup_history(self._history_client)

        keys = [i.instrument_key for i in self.instruments]

        def _on_status(st: str) -> None:
            if st == "CONNECTED":
                self._feed_status = FeedStatus.CONNECTED
            elif st == "CONNECTING":
                self._feed_status = FeedStatus.CONNECTING
            elif st == "DISCONNECTED":
                self._feed_status = FeedStatus.DISCONNECTED
                self._reconnect_count += 1
            self.store.log_health_event(datetime.now(IST), "WS_STATUS", st)

        self._ws_client = UpstoxWebSocketClient(
            api_client=api_client,
            instrument_keys=keys,
            mode=self.settings.ws_mode,
            on_tick=self.ingest_tick,
            on_status=_on_status,
        )
        loop = asyncio.get_running_loop()
        self._ws_client.start(loop)
        while not self._stop_event.is_set():
            await asyncio.sleep(1.0)

    def shutdown(self) -> None:
        """Gracefully stop feeds, flush incomplete state metadata, and close SQLite WAL."""
        self._stop_event.set()
        if self._ws_client is not None:
            self._ws_client.stop()
        incomplete = self.aggregator.flush_incomplete()
        if incomplete:
            self.store.upsert_candles(incomplete)
        self.store.set_state("last_shutdown_ist", datetime.now(IST).isoformat(), datetime.now(IST))
        self.store.close()
