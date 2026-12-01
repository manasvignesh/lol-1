# Phase 6 — Real-Time Telegram Notifications & Interactive Trade Management

> **Date:** 2026-11-27  
> **Status:** Offline/Mocked Implementation **COMPLETE** (`40/40` tests passing); Live Telegram API Delivery **`BLOCKED`** pending `TELEGRAM_BOT_TOKEN` & chat IDs in `.env`

---

## 1. Notification & Interaction Architecture

| Component | Path | Responsibility |
| :--- | :--- | :--- |
| **Message Formatters** | `src/nse_assistant/alerts/formatter.py` | 16-field Research Entry alerts + inline buttons, AI-independent Urgent Exit alerts, System Health & Daily Reports |
| **Priority Dispatcher** | `src/nse_assistant/alerts/dispatcher.py` | `PriorityNotificationDispatcher` (`CRITICAL_EXIT=0` > `HEALTH=1` > `ENTRY=2` > `REPORT=3`), SQLite `notifications` persistence, `RetryAfter` & `NetworkError` retries, latency instrumentation |
| **Interactive Bot** | `src/nse_assistant/alerts/bot.py` | `TradingTelegramBot` (`python-telegram-bot==22.8`), strict user/chat allowlist, 12 commands, idempotent callbacks (`processed_callbacks`), live price/expiry/capital revalidation |
| **Config & Persistence** | `src/nse_assistant/config.py`, `sqlite_store.py` | `TELEGRAM_*` `SecretStr` settings + `notifications` & `processed_callbacks` SQLite WAL tables |

---

## 2. Latency & Reliability Instrumentation (`reports/phase6_notification_metrics.json`)
* Measured separately per dispatched event:
  * `detection_to_creation_ms`
  * `creation_to_dispatch_ms`
  * `api_ack_ms`
  * `device_delivery_ms`: `null` (explicitly unobservable via Telegram Bot API)
* Urgent `CRITICAL_EXIT` events bypass `ENTRY` and `REPORT` queues and execute independently of Hydrogen AI availability.

---

## 3. Test Evidence (`uv run pytest -v`)
All **40 tests** (36 Phase 1–5.2 regression tests + 4 Phase 6 tests) passed in **`9.87s`**:
* `tests/test_telegram_alerts_and_bot.py`: Verified unauthorized access rejection, `/budget` & `/risk` confirmation guards, `/pause` & `/resume`, entry/exit formatting, expired entry rejection, duplicate callback suppression, `CRITICAL_EXIT` priority over `REPORT`/`ENTRY`, `RetryAfter` + `NetworkError` retries, and SQLite `SENT` persistence.
* `tests/test_phase6_50_stock_e2e.py`: Verified full 50-stock offline simulated session (candidate detection $\rightarrow$ risk reservation $\rightarrow$ mocked Hydrogen Low review $\rightarrow$ entry notification $\rightarrow$ `/confirm` entry $\rightarrow$ target hit $\rightarrow$ urgent exit notification $\rightarrow$ `/confirm` exit $\rightarrow$ ledger invariant verified) and exported `reports/phase6_notification_metrics.json`.

---

## 4. Remaining Blockers
1. **Live Telegram API Delivery (`BLOCKED`):** No `TELEGRAM_BOT_TOKEN` / `TELEGRAM_ALLOWED_CHAT_IDS` configured in `.env`. Follow `TELEGRAM_SETUP.md` to enable live mobile delivery.
2. **Live Upstox Connectivity & Real-Money Validation (`BLOCKED`):** All strategies remain `BLOCKED` from real-money alerts until validated on 12 months of real NSE historical data.
