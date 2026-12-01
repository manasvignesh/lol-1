"""Persistent SQLite storage configured with Write-Ahead Logging (WAL)."""

import sqlite3
from datetime import datetime
from pathlib import Path

from nse_assistant.models import CandleBar, InstrumentInfo, Timeframe


class SQLiteStore:
    """Crash-safe SQLite WAL store for instruments, candles, state, and health events."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._configure_wal()
        self._init_schema()

    def _configure_wal(self) -> None:
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._conn.execute("PRAGMA foreign_keys=ON;")
        self._conn.execute("PRAGMA busy_timeout=5000;")

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS instruments (
                instrument_key TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                name TEXT NOT NULL DEFAULT '',
                isin TEXT NOT NULL DEFAULT '',
                sector TEXT NOT NULL DEFAULT 'UNKNOWN',
                exchange TEXT NOT NULL DEFAULT 'NSE_EQ'
            );

            CREATE TABLE IF NOT EXISTS candles (
                instrument_key TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                ts_ist TEXT NOT NULL,
                open REAL NOT NULL,
                high REAL NOT NULL,
                low REAL NOT NULL,
                close REAL NOT NULL,
                volume INTEGER NOT NULL,
                tick_count INTEGER NOT NULL DEFAULT 0,
                is_complete INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (instrument_key, timeframe, ts_ist)
            );

            CREATE INDEX IF NOT EXISTS idx_candles_lookup
                ON candles (instrument_key, timeframe, ts_ist DESC);

            CREATE TABLE IF NOT EXISTS app_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at_ist TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS health_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts_ist TEXT NOT NULL,
                event_type TEXT NOT NULL,
                details TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS daily_configs (
                session_date TEXT PRIMARY KEY,
                config_json TEXT NOT NULL,
                updated_at_ist TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS positions (
                position_id TEXT PRIMARY KEY,
                session_date TEXT NOT NULL,
                instrument_key TEXT NOT NULL,
                symbol TEXT NOT NULL,
                strategy_id TEXT NOT NULL,
                state TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                updated_at_ist TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS capital_ledger_events (
                event_id TEXT PRIMARY KEY,
                session_date TEXT NOT NULL,
                ts_ist TEXT NOT NULL,
                event_type TEXT NOT NULL,
                amount_inr REAL NOT NULL,
                details TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS risk_rejections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_date TEXT NOT NULL,
                ts_ist TEXT NOT NULL,
                instrument_key TEXT NOT NULL,
                symbol TEXT NOT NULL,
                strategy_id TEXT NOT NULL,
                reasons_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS notifications (
                event_id TEXT PRIMARY KEY,
                session_date TEXT NOT NULL,
                priority INTEGER NOT NULL,
                status TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                last_error TEXT NOT NULL DEFAULT '',
                created_at_ist TEXT NOT NULL,
                dispatched_at_ist TEXT
            );

            CREATE TABLE IF NOT EXISTS processed_callbacks (
                callback_id TEXT PRIMARY KEY,
                ts_ist TEXT NOT NULL
            );
            """
        )
        self._conn.commit()

    def journal_mode(self) -> str:
        """Return active SQLite journal mode (expected: 'wal')."""
        row = self._conn.execute("PRAGMA journal_mode;").fetchone()
        return str(row[0]).lower() if row else ""

    def upsert_instruments(self, instruments: list[InstrumentInfo]) -> None:
        """Persist resolved Nifty 50 instruments."""
        self._conn.executemany(
            """
            INSERT INTO instruments (instrument_key, symbol, name, isin, sector, exchange)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(instrument_key) DO UPDATE SET
                symbol=excluded.symbol,
                name=excluded.name,
                isin=excluded.isin,
                sector=excluded.sector,
                exchange=excluded.exchange
            """,
            [
                (i.instrument_key, i.symbol, i.name, i.isin, i.sector, i.exchange)
                for i in instruments
            ],
        )
        self._conn.commit()

    def load_instruments(self) -> list[InstrumentInfo]:
        """Load persisted instruments."""
        rows = self._conn.execute(
            "SELECT instrument_key, symbol, name, isin, sector, exchange FROM instruments ORDER BY symbol"
        ).fetchall()
        return [InstrumentInfo(**dict(r)) for r in rows]

    def upsert_candles(self, bars: list[CandleBar]) -> int:
        """Insert or update finalized/backfilled candles atomically."""
        if not bars:
            return 0
        self._conn.executemany(
            """
            INSERT INTO candles (
                instrument_key, timeframe, ts_ist, open, high, low, close, volume, tick_count, is_complete
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(instrument_key, timeframe, ts_ist) DO UPDATE SET
                open=excluded.open,
                high=excluded.high,
                low=excluded.low,
                close=excluded.close,
                volume=excluded.volume,
                tick_count=excluded.tick_count,
                is_complete=excluded.is_complete
            """,
            [
                (
                    b.instrument_key,
                    b.timeframe.value,
                    b.ts_ist.isoformat(),
                    b.open,
                    b.high,
                    b.low,
                    b.close,
                    b.volume,
                    b.tick_count,
                    int(b.is_complete),
                )
                for b in bars
            ],
        )
        self._conn.commit()
        return len(bars)

    def fetch_candles(
        self, instrument_key: str, timeframe: Timeframe, limit: int = 200
    ) -> list[CandleBar]:
        """Return recent candles ordered oldest -> newest."""
        rows = self._conn.execute(
            """
            SELECT instrument_key, timeframe, ts_ist, open, high, low, close, volume, tick_count, is_complete
            FROM candles
            WHERE instrument_key = ? AND timeframe = ?
            ORDER BY ts_ist DESC
            LIMIT ?
            """,
            (instrument_key, timeframe.value, limit),
        ).fetchall()
        result = [
            CandleBar(
                instrument_key=r["instrument_key"],
                timeframe=Timeframe(r["timeframe"]),
                ts_ist=datetime.fromisoformat(r["ts_ist"]),
                open=r["open"],
                high=r["high"],
                low=r["low"],
                close=r["close"],
                volume=r["volume"],
                tick_count=r["tick_count"],
                is_complete=bool(r["is_complete"]),
            )
            for r in reversed(rows)
        ]
        return result

    def set_state(self, key: str, value: str, now_ist: datetime) -> None:
        """Persist key-value state for crash/restart recovery."""
        self._conn.execute(
            """
            INSERT INTO app_state (key, value, updated_at_ist)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value=excluded.value,
                updated_at_ist=excluded.updated_at_ist
            """,
            (key, value, now_ist.isoformat()),
        )
        self._conn.commit()

    def get_state(self, key: str) -> str | None:
        """Retrieve persisted state value."""
        row = self._conn.execute("SELECT value FROM app_state WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else None

    def log_health_event(self, ts_ist: datetime, event_type: str, details: str = "") -> None:
        """Record system health/reconnect/stale events."""
        self._conn.execute(
            "INSERT INTO health_events (ts_ist, event_type, details) VALUES (?, ?, ?)",
            (ts_ist.isoformat(), event_type, details),
        )
        self._conn.commit()

    def close(self) -> None:
        """Checkpoint WAL and close SQLite connection cleanly."""
        try:
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        except sqlite3.Error:
            pass
        self._conn.close()
