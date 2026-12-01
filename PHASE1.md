# Phase 1 — Market Data & Continuous Monitoring Infrastructure

> **Date:** 2026-11-27  
> **Status:** COMPLETE (Offline/Mocked Verified; Live Upstox Connectivity **BLOCKED** pending user credentials)  
> **Runtime:** Python `3.12.14` (`uv.lock` reproducible lockfile, 37 packages)

---

## 1. Implementation Details

| Module | Path | Responsibility |
| :--- | :--- | :--- |
| **Config & Secrets** | `src/nse_assistant/config.py`, `.env.example`, `.gitignore` | Pydantic Settings (`SecretStr` for keys/tokens), `.gitignore` excludes `.env`, `tokens/`, `data/`, `*.db*` |
| **Auth & Token Store** | `src/nse_assistant/auth/token_store.py` | Upstox OAuth2 URL builder, `LoginApi` code exchange, daily `03:30 IST` expiry enforcement |
| **NSE Calendar & IST** | `src/nse_assistant/market/calendar.py` | `Asia/Kolkata` timezone normalization, `PRE_MARKET` / `OPEN` / `POST_MARKET` / `CLOSED`, 2026 NSE holidays |
| **Nifty 50 Universe** | `src/nse_assistant/market/universe.py` | Live NSE Nifty 50 + Upstox `NSE.json.gz` resolver (`NSE_EQ\|<ISIN>`), local JSON cache + 50-stock offline fallback |
| **Candle Aggregator** | `src/nse_assistant/market/aggregator.py` | IST-aligned `1m`, `5m`, `15m` OHLCV bars; incomplete bar tracking; duplicate, out-of-order, and gap detection |
| **Upstox SDK Adapters** | `src/nse_assistant/market/ws_client.py`, `history.py` | Direct `MarketDataStreamerV3` (`auto_reconnect`) + `HistoryV3Api` (month-chunked pagination & backoff) |
| **Stale Watchdog** | `src/nse_assistant/market/watchdog.py` | Per-instrument & global tick freshness check; flags `FeedStatus.STALE` during open hours |
| **SQLite WAL Store** | `src/nse_assistant/storage/sqlite_store.py` | `PRAGMA journal_mode=WAL`, atomic candle/instrument upserts, `app_state` crash recovery, `health_events` |
| **Offline Replay** | `src/nse_assistant/market/replay.py` | Deterministic 50-stock intraday tick generator & paced async stream for off-hours testing |
| **Terminal Monitor & CLI** | `src/nse_assistant/monitor/terminal.py`, `main.py`, `engine.py` | One-command `nse-assistant` CLI, `rich.live` terminal panel, `SIGINT`/`SIGTERM` graceful shutdown |
| **AI Interface Stub** | `src/nse_assistant/ai/base.py` | Provider-independent `IntelligenceProvider` protocol + `NoOpIntelligenceProvider` (zero AI calls in Phase 1) |

---

## 2. Test Evidence (`uv run pytest -v`)

All **10 unit and integration tests** passed in `3.18s` after the final edit:

| Test | What Was Verified | Result |
| :--- | :--- | :---: |
| `tests/test_aggregator.py::test_reference_1m_5m_15m_ohlcv_and_incomplete_bar` | Exact OHLCV math for `1m`, `5m`, `15m` bars & incomplete bar state | **PASSED** |
| `tests/test_aggregator.py::test_duplicate_out_of_order_and_gap_detection` | Duplicate tick drop, OOO rejection, and missing-bar gap detection | **PASSED** |
| `tests/test_calendar_and_auth.py::test_nse_calendar_session_phases` | IST session phases, weekends, 2026 NSE holidays, `previous_trading_day` | **PASSED** |
| `tests/test_calendar_and_auth.py::test_upstox_daily_token_expiry` | Daily `03:30 IST` token expiry & expired token rejection | **PASSED** |
| `tests/test_replay_and_scale.py::test_50_instruments_offline_replay_and_metrics` | Simultaneous 50-stock replay (4,000 ticks $\rightarrow$ 1,150 bars persisted) | **PASSED** |
| `tests/test_storage_and_recovery.py::test_sqlite_wal_survives_restart` | `PRAGMA journal_mode=WAL` & persisted state/candles across engine restart | **PASSED** |
| `tests/test_storage_and_recovery.py::test_stale_data_detection_blocks_live_validity` | Feed transitions to `FeedStatus.STALE` after threshold exceeded | **PASSED** |
| `tests/test_storage_and_recovery.py::test_gap_recovery_from_mocked_upstox_history` | Missing `09:16` bar backfilled via mocked `HistoryV3Api` | **PASSED** |
| `tests/test_ws_client.py::test_parse_upstox_v3_ltpc_and_full_feed` | Protobuf-decoded `ltpc` & `fullFeed` normalization | **PASSED** |
| `tests/test_ws_client.py::test_websocket_auto_reconnect_and_status_callbacks` | `MarketDataStreamerV3.auto_reconnect` & disconnect/reconnect callbacks | **PASSED** |

---

## 3. Performance Measurements (Measured on Windows 11, Python 3.12.14)

Measured via `uv run nse-assistant --mode replay --replay-minutes 3 --replay-speed 0.0` (50 instruments, 600 ticks, 100 completed bars):
* **Process Memory RSS:** `53.2 MB`
* **Average Tick Processing Latency:** `0.030 ms` per tick (includes watchdog, 3-timeframe aggregation, and SQLite WAL persistence)
* **TA-Lib 50-Stock × 3-Timeframe Benchmark (Phase 0):** `11.00 ms` total

---

## 4. Acceptance Criteria & Live Verification Status

| Criterion | Status | Notes |
| :--- | :---: | :--- |
| All 50 instruments monitored simultaneously | **PASSED** | Verified in 50-stock replay & `MarketDataStreamerV3` subscription wiring |
| Candle aggregation verified against reference data | **PASSED** | Verified `1m`, `5m`, `15m` OHLCV, incomplete, duplicate, OOO, gaps |
| Network interruption & reconnection tests pass | **PASSED (Mocked)** | Verified `auto_reconnect(True, interval=3, retry_count=20)` & status callbacks |
| Missing market data detected & recovered | **PASSED (Mocked)** | Verified gap detection + `HistoryV3Api` backfill |
| Stale market data cannot be treated as valid live data | **PASSED** | `FeedWatchdog` marks feed `FeedStatus.STALE` |
| Historical replay works offline | **PASSED** | `nse-assistant --mode replay` verified end-to-end |
| Application state survives restart | **PASSED** | SQLite WAL verified across engine shutdown/restart |
| Live Upstox OAuth login & live WebSocket market feed | **BLOCKED** | No `UPSTOX_API_KEY` / `UPSTOX_API_SECRET` / `UPSTOX_ACCESS_TOKEN` configured in `.env` |
| Live NSE Nifty 50 + Upstox master download (`--mode sync-universe`) | **BLOCKED** | Deferred until user runs `uv run nse-assistant --mode sync-universe` in live setup |

---

## 5. Known Limitations & Remaining Blockers

1. **Live Upstox Credentials Required (Blocker for Live Mode):** Copy `.env.example` to `.env`, add your `UPSTOX_API_KEY` and `UPSTOX_API_SECRET`, and run `uv run nse-assistant --mode auth` before running `--mode live`.
2. **No Trading Strategies or Alerts Yet:** Per Phase 1 scope, `NoOpIntelligenceProvider` is a placeholder; indicator signals, risk sizing, and Telegram alerts belong to Phase 2+.
